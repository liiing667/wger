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
# GNU General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License

# Standard Library
import logging

# Django
from django.contrib import messages
from django.contrib.auth.mixins import (
    LoginRequiredMixin,
    PermissionRequiredMixin,
)
from django.db.models import ProtectedError
from django.http.response import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils.translation import (
    gettext as _,
    gettext_lazy,
)
from django.views.generic import (
    CreateView,
    DeleteView,
    ListView,
    TemplateView,
    UpdateView,
    View,
)

# wger
from wger.gym.models import (
    ContractType,
    Gym,
)
from wger.utils.generic_views import (
    WgerDeleteMixin,
    WgerFormMixin,
)


logger = logging.getLogger(__name__)


class AddView(WgerFormMixin, LoginRequiredMixin, PermissionRequiredMixin, CreateView):
    """
    View to add a new contract type
    """

    model = ContractType
    fields = ('name', 'description')
    title = gettext_lazy('Add contract type')
    permission_required = 'gym.add_contracttype'
    member = None

    def get_success_url(self):
        """
        Redirect back to overview page
        """
        return reverse('gym:contract_type:list', kwargs={'gym_pk': self.object.gym_id})

    def dispatch(self, request, *args, **kwargs):
        """
        Can only add contract types in own gym
        """
        if not request.user.is_authenticated:
            return HttpResponseForbidden()

        if request.user.userprofile.gym_id != int(self.kwargs['gym_pk']):
            return HttpResponseForbidden()

        return super(AddView, self).dispatch(request, *args, **kwargs)

    def form_valid(self, form):
        """
        Set the foreign key to the gym object
        """
        form.instance.gym_id = self.kwargs['gym_pk']
        return super(AddView, self).form_valid(form)


class UpdateView(WgerFormMixin, LoginRequiredMixin, PermissionRequiredMixin, UpdateView):
    """
    View to update an existing contract option
    """

    model = ContractType
    fields = ('name', 'description')
    permission_required = 'gym.change_contracttype'

    def dispatch(self, request, *args, **kwargs):
        """
        Can only add contract types in own gym
        """
        if not request.user.is_authenticated:
            return HttpResponseForbidden()

        contract_type = self.get_object()
        if request.user.userprofile.gym_id != contract_type.gym_id:
            return HttpResponseForbidden()

        return super(UpdateView, self).dispatch(request, *args, **kwargs)

    def get_success_url(self):
        """
        Redirect back to overview page
        """
        return reverse('gym:contract_type:list', kwargs={'gym_pk': self.object.gym_id})

    def get_context_data(self, **kwargs):
        """
        Send some additional data to the template
        """
        context = super(UpdateView, self).get_context_data(**kwargs)
        context['title'] = _('Edit {0}').format(self.object)
        return context


class DeleteView(WgerDeleteMixin, LoginRequiredMixin, PermissionRequiredMixin, DeleteView):
    """
    View to delete an existing contract type
    """

    model = ContractType
    permission_required = 'gym.delete_contracttype'
    template_name = 'contract_type/delete.html'

    def dispatch(self, request, *args, **kwargs):
        """
        Can only add contract types in own gym
        """
        if not request.user.is_authenticated:
            return HttpResponseForbidden()

        contract_type = self.get_object()
        if request.user.userprofile.gym_id != contract_type.gym_id:
            return HttpResponseForbidden()

        return super(DeleteView, self).dispatch(request, *args, **kwargs)

    def get_success_url(self):
        """
        Redirect back to overview page
        """
        return reverse('gym:contract_type:list', kwargs={'gym_pk': self.object.gym_id})

    def get_context_data(self, **kwargs):
        """
        Send some additional data to the template
        """
        context = super(DeleteView, self).get_context_data(**kwargs)
        context['title'] = _('Delete {0}').format(self.object)
        context['contract_count'] = self.object.contract_set.count()
        return context

    def post(self, request, *args, **kwargs):
        """
        Delete unused types, but retire referenced types to preserve contracts.
        """
        self.object = self.get_object()
        if self.object.contract_set.exists():
            self.object.retire(request.user)
            messages.success(
                request,
                _(
                    'Contract type "{0}" is used by contracts. It was retired instead of '
                    'deleted; existing contracts keep their agreed terms.'
                ).format(self.object.name),
            )
            return redirect(self.get_success_url())

        try:
            return super().post(request, *args, **kwargs)
        except ProtectedError:
            messages.error(
                request,
                _(
                    'Contract type "{0}" is referenced and cannot be deleted. Retire it instead.'
                ).format(self.object.name),
            )
            return redirect(self.get_success_url())


class RetireView(LoginRequiredMixin, PermissionRequiredMixin, TemplateView):
    """
    Confirm retirement of a contract type.
    """

    model = ContractType
    template_name = 'contract_type/retire.html'
    permission_required = 'gym.change_contracttype'
    contract_type = None

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return HttpResponseForbidden()

        self.contract_type = self.get_object()
        if request.user.userprofile.gym_id != self.contract_type.gym_id:
            return HttpResponseForbidden()
        return super().dispatch(request, *args, **kwargs)

    def get_object(self):
        return get_object_or_404(ContractType, pk=self.kwargs['pk'])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['title'] = _('Retire {0}').format(self.contract_type)
        context['contract_type'] = self.contract_type
        context['contract_count'] = self.contract_type.contract_set.count()
        return context

    def post(self, request, *args, **kwargs):
        self.contract_type.retire(request.user)
        messages.success(
            request,
            _(
                'Contract type "{0}" is retired. It is no longer offered for new contracts; '
                'existing contracts remain readable.'
            ).format(self.contract_type.name),
        )
        return redirect(
            reverse('gym:contract_type:list', kwargs={'gym_pk': self.contract_type.gym_id})
        )


class ReactivateView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """
    Make a retired contract type available for new contracts again.
    """

    permission_required = 'gym.change_contracttype'

    def post(self, request, pk):
        contract_type = get_object_or_404(ContractType, pk=pk)
        if request.user.userprofile.gym_id != contract_type.gym_id:
            return HttpResponseForbidden()
        contract_type.reactivate()
        messages.success(
            request,
            _('Contract type "{0}" is active again for new contracts.').format(contract_type.name),
        )
        return redirect(reverse('gym:contract_type:list', kwargs={'gym_pk': contract_type.gym_id}))


class ListView(LoginRequiredMixin, PermissionRequiredMixin, ListView):
    """
    Overview of all available contract options
    """

    model = ContractType
    permission_required = 'gym.add_contracttype'
    template_name = 'contract_type/list.html'
    gym = None

    def get_queryset(self):
        """
        Only contract types for current gym
        """
        return ContractType.objects.filter(gym=self.gym)

    def dispatch(self, request, *args, **kwargs):
        """
        Can only list contract types in own gym
        """
        if not request.user.is_authenticated:
            return HttpResponseForbidden()

        self.gym = get_object_or_404(Gym, id=self.kwargs['gym_pk'])
        if request.user.userprofile.gym_id != self.gym.id:
            return HttpResponseForbidden()

        return super(ListView, self).dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        """
        Send some additional data to the template
        """
        context = super(ListView, self).get_context_data(**kwargs)
        context['gym'] = self.gym
        return context
