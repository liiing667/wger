# -*- coding: utf-8 -*-

# This file is part of wger Workout Manager.
#
# wger Workout Manager is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# wger Workout Manager is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

# Standard Library
import logging

# Django
from django.contrib import messages
from django.contrib.auth.mixins import (
    LoginRequiredMixin,
    PermissionRequiredMixin,
)
from django.contrib.auth.models import User
from django.http.response import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect
from django.utils.translation import (
    gettext as _,
    gettext_lazy,
)
from django.views.generic import (
    CreateView as BaseCreateView,
    DetailView as BaseDetailView,
    ListView as BaseListView,
    UpdateView as BaseUpdateView,
    View,
)

# wger
from wger.gym.contract_forms import (
    ConflictResolutionForm,
    ContractUpdateForm,
)
from wger.gym.contract_revisions import (
    ContractRevisionError,
    apply_values,
    build_comparison,
    confirm_conflict,
    create_conflict_revision,
    create_initial_revision,
    discard_conflict,
    pending_revisions,
    values_from_form,
)
from wger.gym.helpers import is_same_gym
from wger.gym.models import (
    Contract,
    ContractOption,
    ContractRevision,
    ContractType,
)
from wger.utils.generic_views import WgerFormMixin


logger = logging.getLogger(__name__)


def scope_contract_form(form, member: User, contract: Contract | None = None):
    """Limit contract choices to the member's gym and keep a bound retired type."""
    gym_id = member.userprofile.gym_id
    type_queryset = ContractType.objects.filter(gym_id=gym_id)
    option_queryset = ContractOption.objects.filter(gym_id=gym_id)

    if contract is not None:
        type_queryset = type_queryset.filter(is_active=True)
        if contract.contract_type_id:
            type_queryset = type_queryset | ContractType.objects.filter(
                pk=contract.contract_type_id
            )
        selected_option_ids = contract.options.values_list('pk', flat=True)
        option_queryset = option_queryset | ContractOption.objects.filter(
            pk__in=selected_option_ids
        )
    else:
        type_queryset = type_queryset.filter(is_active=True)

    form.fields['contract_type'].queryset = type_queryset.distinct()
    form.fields['options'].queryset = option_queryset.distinct()
    return form


def get_accessible_contract(request, pk):
    """Return a contract after checking that the manager shares its member's gym."""
    if not request.user.is_authenticated:
        return None
    contract = get_object_or_404(Contract, pk=pk)
    if not is_same_gym(contract.member, request.user):
        return None
    return contract


def get_accessible_revision(request, pk):
    """Return a contract revision after checking the gym of its contract."""
    if not request.user.is_authenticated:
        return None
    revision = get_object_or_404(ContractRevision, pk=pk)
    if not is_same_gym(revision.contract.member, request.user):
        return None
    return revision


class AddView(WgerFormMixin, LoginRequiredMixin, PermissionRequiredMixin, BaseCreateView):
    """
    View to add a new contract
    """

    model = Contract
    fields = (
        'contract_type',
        'options',
        'amount',
        'payment',
        'is_active',
        'date_start',
        'date_end',
        'email',
        'zip_code',
        'city',
        'street',
        'phone',
        'profession',
        'note',
    )
    title = gettext_lazy('Add contract')
    permission_required = 'gym.add_contract'
    member = None

    def get_initial(self):
        """
        Get the initial data for new contracts

        Since the user's data probably didn't change between one contract and the
        next, try to fill in as much data as possible from previous ones or the
        user's profile
        """
        out = {}
        if Contract.objects.filter(member=self.member).exists():
            last_contract = Contract.objects.filter(member=self.member).first()
            for key in (
                'amount',
                'payment',
                'email',
                'zip_code',
                'city',
                'street',
                'phone',
                'profession',
            ):
                out[key] = getattr(last_contract, key)
        elif self.member.email:
            out['email'] = self.member.email

        return out

    def dispatch(self, request, *args, **kwargs):
        """
        Can only add documents to users in own gym
        """
        if not request.user.is_authenticated:
            return HttpResponseForbidden()

        user = get_object_or_404(User, pk=self.kwargs['user_pk'])
        self.member = user
        if not is_same_gym(user, request.user):
            return HttpResponseForbidden()
        return super(AddView, self).dispatch(request, *args, **kwargs)

    def get_form(self, form_class=None):
        return scope_contract_form(super().get_form(form_class), self.member)

    def form_valid(self, form):
        """
        Set user instances and record the initial agreed revision.
        """
        form.instance.member = self.member
        form.instance.user = self.request.user
        response = super(AddView, self).form_valid(form)
        create_initial_revision(self.object, self.request.user)
        return response


class DetailView(LoginRequiredMixin, PermissionRequiredMixin, BaseDetailView):
    """
    Detail view of a member's contract
    """

    model = Contract
    template_name = 'contract/view.html'
    permission_required = 'gym.add_contract'

    def dispatch(self, request, *args, **kwargs):
        """
        Can only see contracts for own gym
        """
        if not request.user.is_authenticated:
            return HttpResponseForbidden()

        contract = self.get_object()
        if not is_same_gym(contract.member, request.user):
            return HttpResponseForbidden()
        return super(DetailView, self).dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        """
        Add pending conflict reviews for the contract.
        """
        context = super().get_context_data(**kwargs)
        context['pending_revisions'] = pending_revisions(self.object)
        return context


class UpdateView(WgerFormMixin, LoginRequiredMixin, PermissionRequiredMixin, BaseUpdateView):
    """
    View to update an existing contract.

    A form based on an older contract version is preserved as a pending conflict
    instead of overwriting the newer effective terms.
    """

    model = Contract
    form_class = ContractUpdateForm
    permission_required = 'gym.change_contract'
    template_name = 'contract/edit_form.html'

    def dispatch(self, request, *args, **kwargs):
        """
        Only managers for the contract's gym can edit it.
        """
        if not request.user.is_authenticated:
            return HttpResponseForbidden()

        contract = self.get_object()
        if not is_same_gym(contract.member, request.user):
            return HttpResponseForbidden()
        return super(UpdateView, self).dispatch(request, *args, **kwargs)

    def get_form(self, form_class=None):
        form = scope_contract_form(super().get_form(form_class), self.object.member, self.object)
        form.fields['base_version'].initial = self.object.version
        return form

    def get_context_data(self, **kwargs):
        """
        Send some additional data to the template
        """
        context = super(UpdateView, self).get_context_data(**kwargs)
        context['title'] = _('Edit {0}').format(self.object)
        context['pending_revisions'] = pending_revisions(self.object)
        return context

    def form_valid(self, form):
        """
        Apply a current form directly or store a stale submission for review.
        """
        base_version = form.cleaned_data.get('base_version')
        if base_version is not None and base_version != self.object.version:
            revision = create_conflict_revision(self.object, form, self.request.user)
            messages.warning(
                self.request,
                _(
                    'This form used an older version of the contract. Its values were '
                    'preserved and await review; the contract was not changed.'
                ),
            )
            return redirect('gym:contract:revision-review', pk=revision.pk)

        values = values_from_form(form)
        revision = apply_values(
            self.object,
            values,
            self.request.user,
            form.cleaned_data.get('change_note', '') or '',
        )
        messages.success(
            self.request,
            _('Contract saved. Revision {0} records the agreed change.').format(revision.sequence),
        )
        return redirect(self.object.get_absolute_url())


class ListView(LoginRequiredMixin, PermissionRequiredMixin, BaseListView):
    """
    Overview of all contracts for one member.
    """

    model = Contract
    permission_required = 'gym.add_contract'
    template_name = 'contract/list.html'
    member = None

    def get_queryset(self):
        """
        Only contracts for the current member.
        """
        return Contract.objects.filter(member=self.member)

    def dispatch(self, request, *args, **kwargs):
        """
        Can only list contracts in the manager's own gym.
        """
        if not request.user.is_authenticated:
            return HttpResponseForbidden()

        self.member = get_object_or_404(User, id=self.kwargs['user_pk'])
        if not is_same_gym(request.user, self.member):
            return HttpResponseForbidden()

        return super(ListView, self).dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        """
        Send some additional data to the template
        """
        context = super(ListView, self).get_context_data(**kwargs)
        context['member'] = self.member
        return context


class RevisionListView(LoginRequiredMixin, PermissionRequiredMixin, BaseListView):
    """
    Review history for one contract.
    """

    model = ContractRevision
    template_name = 'contract/revision_list.html'
    permission_required = 'gym.add_contract'
    context_object_name = 'revision_list'
    contract = None

    def dispatch(self, request, *args, **kwargs):
        self.contract = get_accessible_contract(request, self.kwargs['contract_pk'])
        if self.contract is None:
            return HttpResponseForbidden()
        return super().dispatch(request, *args, **kwargs)

    def get_queryset(self):
        return self.contract.revisions.all()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['contract'] = self.contract
        context['pending_revisions'] = pending_revisions(self.contract)
        return context


class RevisionDetailView(LoginRequiredMixin, PermissionRequiredMixin, BaseDetailView):
    """
    Detail page for one effective or discarded contract revision.
    """

    model = ContractRevision
    template_name = 'contract/revision_detail.html'
    permission_required = 'gym.add_contract'
    revision = None

    def dispatch(self, request, *args, **kwargs):
        self.revision = get_accessible_revision(request, self.kwargs['pk'])
        if self.revision is None:
            return HttpResponseForbidden()
        return super().dispatch(request, *args, **kwargs)

    def get_object(self, queryset=None):
        return self.revision

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        revision = self.object
        if revision.status == ContractRevision.Status.EFFECTIVE and revision.after_snapshot:
            context['comparison_rows'] = build_comparison(
                revision.before_snapshot or revision.base_snapshot,
                revision.after_snapshot,
            )
        elif revision.proposed_snapshot:
            context['comparison_rows'] = build_comparison(
                revision.base_snapshot,
                revision.proposed_snapshot,
            )
        else:
            context['comparison_rows'] = []
        context['resolution_form'] = ConflictResolutionForm(
            initial={'explanation': revision.explanation},
        )
        return context


class RevisionReviewView(LoginRequiredMixin, PermissionRequiredMixin, BaseDetailView):
    """
    Conflict review page showing the original terms and preserved manager input.
    """

    model = ContractRevision
    template_name = 'contract/revision_review.html'
    permission_required = 'gym.change_contract'
    revision = None

    def dispatch(self, request, *args, **kwargs):
        self.revision = get_accessible_revision(request, self.kwargs['pk'])
        if self.revision is None:
            return HttpResponseForbidden()
        return super().dispatch(request, *args, **kwargs)

    def get_object(self, queryset=None):
        return self.revision

    def get(self, request, *args, **kwargs):
        if self.revision.status != ContractRevision.Status.PENDING:
            return redirect(self.revision.get_absolute_url())
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        revision = self.object
        context['comparison_rows'] = build_comparison(
            revision.base_snapshot,
            revision.proposed_snapshot,
        )
        context['resolution_form'] = ConflictResolutionForm(
            initial={'explanation': revision.explanation},
        )
        return context


class RevisionConfirmView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """
    Confirm a pending conflict and apply the preserved manager input.
    """

    permission_required = 'gym.change_contract'

    def post(self, request, pk):
        revision = get_accessible_revision(request, pk)
        if revision is None:
            return HttpResponseForbidden()

        form = ConflictResolutionForm(request.POST)
        if not form.is_valid():
            messages.error(request, _('Please provide a valid resolution note.'))
            return redirect('gym:contract:revision-review', pk=pk)

        try:
            revision = confirm_conflict(
                revision,
                request.user,
                form.cleaned_data.get('explanation', ''),
            )
        except ContractRevisionError as error:
            messages.error(request, str(error))
            return redirect('gym:contract:revision-review', pk=pk)

        messages.success(
            request,
            _('Manager input was confirmed and applied as revision {0}.').format(revision.sequence),
        )
        return redirect(revision.get_absolute_url())


class RevisionDiscardView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """
    Discard a pending conflict without making its submitted values effective.
    """

    permission_required = 'gym.change_contract'

    def post(self, request, pk):
        revision = get_accessible_revision(request, pk)
        if revision is None:
            return HttpResponseForbidden()

        try:
            discard_conflict(revision, request.user, request.POST.get('explanation', '').strip())
        except ContractRevisionError as error:
            messages.error(request, str(error))
            return redirect('gym:contract:revision-review', pk=pk)

        messages.success(request, _('The unconfirmed change was discarded.'))
        return redirect('gym:contract:revisions', contract_pk=revision.contract_id)
