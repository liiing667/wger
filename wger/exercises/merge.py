#  This file is part of wger Workout Manager <https://github.com/wger-project>.
#  Copyright (C) 2013 - 2026 wger Team
#
#  wger Workout Manager is free software: you can redistribute it and/or modify
#  it under the terms of the GNU Affero General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  wger Workout Manager is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU Affero General Public License for more details.
#
#  You should have received a copy of the GNU Affero General Public License
#  along with this program.  If not, see <http://www.gnu.org/licenses/>.

# Standard Library
import pathlib

# Django
from django.db import transaction


LICENSE_FIELDS = (
    'license_title',
    'license_object_url',
    'license_author',
    'license_author_url',
    'license_derivative_source_url',
)


def _exercise_payload(exercise) -> dict:
    translation = exercise.get_translation()
    return {
        'pk': exercise.pk,
        'uuid': str(exercise.uuid),
        'name': translation.name if translation else '',
        'license_author': exercise.license_author,
        'license': exercise.license_id,
        'license_title': exercise.license_title,
        'license_object_url': exercise.license_object_url,
        'license_author_url': exercise.license_author_url,
        'license_derivative_source_url': exercise.license_derivative_source_url,
    }


def _translation_payload(translation) -> dict:
    return {
        'pk': translation.pk,
        'uuid': str(translation.uuid),
        'language': translation.language.short_name,
        'language_id': translation.language_id,
        'name': translation.name,
        'description_source': translation.description_source,
        'description': translation.description,
        'license_author': translation.license_author,
        'license': translation.license_id,
        'license_title': translation.license_title,
        'license_object_url': translation.license_object_url,
        'license_author_url': translation.license_author_url,
        'license_derivative_source_url': translation.license_derivative_source_url,
    }


def _image_payload(image) -> dict:
    return {
        'pk': image.pk,
        'uuid': str(image.uuid),
        'name': image.image.name,
        'is_main': image.is_main,
        'license_author': image.license_author,
    }


def _video_payload(video) -> dict:
    return {
        'pk': video.pk,
        'uuid': str(video.uuid),
        'name': video.video.name,
        'is_main': video.is_main,
        'license_author': video.license_author,
    }


def _text_differs(left: str, right: str) -> bool:
    return (left or '').strip() != (right or '').strip()


def _author_parts(*authors: str) -> list[str]:
    parts = []
    for author in authors:
        for part in (author or '').split(','):
            part = part.strip()
            if part and part not in parts:
                parts.append(part)
    return parts


def _merge_author(left: str, right: str) -> str:
    if not right or right.strip() in (left or ''):
        return left
    if not left:
        return right
    if left.strip() in right:
        return right
    return ', '.join(_author_parts(left, right))


def build_merge_plan(
    source,
    replacement,
    transfer_media: bool = False,
    transfer_translations: bool = False,
) -> dict:
    """Build a reviewable snapshot of everything the merge would touch."""
    # wger
    from wger.manager.models import WorkoutLog
    from wger.manager.models.slot_entry import SlotEntry

    source_translations = list(
        source.translations.select_related('language').prefetch_related(
            'alias_set',
            'exercisecomment_set',
        )
    )
    replacement_translations = list(
        replacement.translations.select_related('language').prefetch_related(
            'alias_set',
            'exercisecomment_set',
        )
    )
    replacement_by_language = {
        translation.language_id: translation for translation in replacement_translations
    }

    same_language = []
    moved_translations = []
    conflicts = []

    for translation in source_translations:
        target = replacement_by_language.get(translation.language_id)
        if target is None:
            moved_translations.append(_translation_payload(translation))
            continue

        differing_fields = []
        if _text_differs(translation.description_source, target.description_source):
            differing_fields.append('description')
            conflicts.append(
                {
                    'type': 'description',
                    'language': translation.language.short_name,
                    'source': _translation_payload(translation),
                    'replacement': _translation_payload(target),
                    'resolution': 'preserve_both',
                }
            )
        if _text_differs(translation.name, target.name):
            differing_fields.append('name')
            conflicts.append(
                {
                    'type': 'translation_name',
                    'language': translation.language.short_name,
                    'source': _translation_payload(translation),
                    'replacement': _translation_payload(target),
                    'resolution': 'keep_source_as_alias',
                }
            )
        if any(
            _text_differs(getattr(translation, field), getattr(target, field))
            for field in LICENSE_FIELDS
        ):
            differing_fields.append('attribution')
            conflicts.append(
                {
                    'type': 'attribution',
                    'scope': 'translation',
                    'language': translation.language.short_name,
                    'source': _translation_payload(translation),
                    'replacement': _translation_payload(target),
                    'resolution': 'preserve_both',
                }
            )

        same_language.append(
            {
                'language': translation.language.short_name,
                'language_id': translation.language_id,
                'source': _translation_payload(translation),
                'replacement': _translation_payload(target),
                'fields': differing_fields,
                'conflict': bool(differing_fields),
                'resolution': 'preserve_both' if differing_fields else 'drop_duplicate',
            }
        )

    source_images = list(source.exerciseimage_set.all())
    replacement_images = list(replacement.exerciseimage_set.all())
    source_videos = list(source.exercisevideo_set.all())
    replacement_videos = list(replacement.exercisevideo_set.all())

    source_main_image = next((image for image in source_images if image.is_main), None)
    replacement_main_image = next((image for image in replacement_images if image.is_main), None)
    if source_main_image and replacement_main_image:
        conflicts.append(
            {
                'type': 'main_image',
                'source': _image_payload(source_main_image),
                'replacement': _image_payload(replacement_main_image),
                'resolution': 'keep_replacement',
            }
        )

    if _text_differs(source.license_author, replacement.license_author) or any(
        _text_differs(getattr(source, field), getattr(replacement, field))
        for field in LICENSE_FIELDS
        if field != 'license_author'
    ):
        conflicts.append(
            {
                'type': 'attribution',
                'scope': 'exercise',
                'source': _exercise_payload(source),
                'replacement': _exercise_payload(replacement),
                'resolution': 'preserve_both',
            }
        )

    if not transfer_translations and source_translations:
        conflicts.append(
            {
                'type': 'translation_transfer',
                'source': [_translation_payload(t) for t in source_translations],
                'replacement': [_translation_payload(t) for t in replacement_translations],
                'resolution': 'enable_transfer_translations',
            }
        )

    if not transfer_media and source_images:
        conflicts.append(
            {
                'type': 'media_transfer',
                'source': [_image_payload(image) for image in source_images],
                'replacement': [_image_payload(image) for image in replacement_images],
                'resolution': 'enable_transfer_media',
            }
        )

    if not transfer_media and source_videos:
        conflicts.append(
            {
                'type': 'video_transfer',
                'source': [_video_payload(video) for video in source_videos],
                'replacement': [_video_payload(video) for video in replacement_videos],
                'resolution': 'enable_transfer_media',
            }
        )

    workout_logs = list(WorkoutLog.objects.filter(exercise=source).values_list('id', flat=True))
    slot_entries = list(SlotEntry.objects.filter(exercise=source).values_list('id', flat=True))
    routine_ids = list(
        SlotEntry.objects.filter(exercise=source)
        .values_list('slot__day__routine_id', flat=True)
        .distinct()
    )
    routine_ids += list(
        WorkoutLog.objects.filter(exercise=source).values_list('routine_id', flat=True).distinct()
    )
    routine_ids = sorted({routine_id for routine_id in routine_ids if routine_id})

    references = {
        'workout_logs': len(workout_logs),
        'slot_entries': len(slot_entries),
        'routine_ids': routine_ids,
        'source': {
            'workout_logs': len(workout_logs),
            'slot_entries': len(slot_entries),
        },
        'replacement': {
            'workout_logs': WorkoutLog.objects.filter(exercise=replacement).count(),
            'slot_entries': SlotEntry.objects.filter(exercise=replacement).count(),
        },
        'conflict': bool(workout_logs or slot_entries),
    }
    if workout_logs or slot_entries:
        conflicts.append(
            {
                'type': 'training_references',
                'source': references['source'],
                'replacement': references['replacement'],
                'resolution': 'move_to_replacement',
            }
        )

    return {
        'source': _exercise_payload(source),
        'replacement': _exercise_payload(replacement),
        'conflicts': conflicts,
        'translations': {
            'move': moved_translations,
            'same_language': same_language,
            'source': [_translation_payload(t) for t in source_translations],
            'replacement': [_translation_payload(t) for t in replacement_translations],
            'transfer': transfer_translations,
        },
        'attribution': {
            'source': _exercise_payload(source),
            'replacement': _exercise_payload(replacement),
            'conflict': any(
                _text_differs(getattr(source, field), getattr(replacement, field))
                for field in LICENSE_FIELDS
            ),
        },
        'main_image': {
            'source': _image_payload(source_main_image) if source_main_image else None,
            'replacement': (
                _image_payload(replacement_main_image) if replacement_main_image else None
            ),
            'source_images': [_image_payload(image) for image in source_images],
            'replacement_images': [_image_payload(image) for image in replacement_images],
            'conflict': bool(source_main_image and replacement_main_image),
            'transfer': transfer_media,
        },
        'videos': {
            'source': [_video_payload(video) for video in source_videos],
            'replacement': [_video_payload(video) for video in replacement_videos],
            'transfer': transfer_media,
        },
        'references': references,
        'transfer_media': transfer_media,
        'transfer_translations': transfer_translations,
    }


def preview_merge(
    source,
    replacement,
    transfer_media: bool = False,
    transfer_translations: bool = False,
) -> dict:
    """Alias for :func:`build_merge_plan`."""
    return build_merge_plan(
        source,
        replacement,
        transfer_media=transfer_media,
        transfer_translations=transfer_translations,
    )


def merge_exercises(
    source,
    replace_by,
    transfer_media: bool = False,
    transfer_translations: bool = False,
):
    """Apply a merge through the exercise model's deletion path."""
    return source.delete(
        replace_by=replace_by,
        transfer_media=transfer_media,
        transfer_translations=transfer_translations,
    )


def merge_exercise_attribution(source, replacement, plan: dict) -> None:
    """Keep both exercise-level author credits on the replacement."""
    changed = []
    author = _merge_author(replacement.license_author, source.license_author)
    if author != replacement.license_author:
        replacement.license_author = author
        changed.append('license_author')

    for field in LICENSE_FIELDS:
        if field == 'license_author':
            continue
        source_value = getattr(source, field)
        if source_value and not getattr(replacement, field):
            setattr(replacement, field, source_value)
            changed.append(field)

    if changed:
        replacement.save(update_fields=changed)


def _merge_translation_content(source, target) -> None:
    """Merge a same-language translation into the replacement's translation."""
    # wger
    from wger.exercises.models import (
        Alias,
        ExerciseComment,
    )

    changed = False
    if source.name and source.name != target.name:
        if not target.name:
            target.name = source.name
            changed = True
        else:
            Alias.objects.get_or_create(
                translation=target,
                alias=source.name,
            )

    source_description = (source.description_source or '').strip()
    target_description = (target.description_source or '').strip()
    if source_description:
        if not target_description:
            target.description_source = source.description_source
            changed = True
        elif _text_differs(source.description_source, target.description_source):
            combined = (
                f'{target.description_source.rstrip()}\n\n{source.description_source.strip()}'
            )
            target.description_source = combined
            changed = True

    author = _merge_author(target.license_author, source.license_author)
    if author != target.license_author:
        target.license_author = author
        changed = True
    for field in LICENSE_FIELDS:
        if field == 'license_author':
            continue
        source_value = getattr(source, field)
        if source_value and not getattr(target, field):
            setattr(target, field, source_value)
            changed = True

    if changed:
        target.save()

    for alias in source.alias_set.all():
        Alias.objects.get_or_create(
            translation=target,
            alias=alias.alias,
        )
    for comment in source.exercisecomment_set.all():
        ExerciseComment.objects.get_or_create(
            translation=target,
            comment=comment.comment,
        )


def merge_translations(source, replacement, plan: dict) -> None:
    """Move missing languages and preserve conflicting same-language content."""
    if not plan.get('transfer_translations'):
        return

    # wger
    from wger.exercises.models import Translation

    for translation in source.translations.select_related('language').all():
        target = replacement.translations.filter(language_id=translation.language_id).first()
        if target is None:
            Translation.objects.filter(pk=translation.pk).update(exercise=replacement)
            continue
        _merge_translation_content(translation, target)


def _media_move(
    model_name: str,
    obj,
    field_name: str,
    upload_to,
    replacement,
) -> dict:
    field = getattr(obj, field_name)
    old_name = field.name
    exercise = obj.exercise
    obj.exercise = replacement
    target_name = ''
    if old_name:
        try:
            target_name = upload_to(obj, old_name)
        except (AttributeError, TypeError):
            extension = pathlib.Path(old_name).suffix
            target_name = f'exercise-images/{replacement.id}/{obj.uuid}{extension}'
    obj.exercise = exercise
    return {
        'model': model_name,
        'pk': obj.pk,
        'uuid': str(obj.uuid),
        'field': field_name,
        'old_name': old_name,
        'target_name': target_name,
        'status': 'pending',
    }


def _preferred_main(images, replacements):
    replacement_main = next((image for image in replacements if image.is_main), None)
    if replacement_main:
        return replacement_main.uuid
    source_main = next((image for image in images if image.is_main), None)
    if source_main:
        return source_main.uuid
    if replacements:
        return replacements[0].uuid
    if images:
        return images[0].uuid
    return None


def transfer_media(source, replacement, plan: dict) -> None:
    """Reassign media to the replacement and leave one main item."""
    if not plan.get('transfer_media'):
        return

    # wger
    from wger.exercises.models import (
        ExerciseImage,
        ExerciseVideo,
    )
    from wger.exercises.models.image import exercise_image_upload_dir
    from wger.exercises.models.video import exercise_video_upload_dir

    images = list(source.exerciseimage_set.all())
    videos = list(source.exercisevideo_set.all())
    replacement_images = list(replacement.exerciseimage_set.all())
    replacement_videos = list(replacement.exercisevideo_set.all())

    image_moves = [
        _media_move(
            'image',
            image,
            'image',
            exercise_image_upload_dir,
            replacement,
        )
        for image in images
    ]
    video_moves = [
        _media_move(
            'video',
            video,
            'video',
            exercise_video_upload_dir,
            replacement,
        )
        for video in videos
    ]
    plan.setdefault('media', {})['moves'] = image_moves + video_moves

    preferred_image = _preferred_main(images, replacement_images)
    preferred_video = _preferred_main(videos, replacement_videos)

    image_pks = [image.pk for image in images]
    video_pks = [video.pk for video in videos]
    if image_pks:
        ExerciseImage.objects.filter(pk__in=image_pks).update(exercise=replacement)
    if video_pks:
        ExerciseVideo.objects.filter(pk__in=video_pks).update(exercise=replacement)

    for image in ExerciseImage.objects.filter(exercise=replacement):
        is_main = image.uuid == preferred_image
        if image.is_main != is_main:
            ExerciseImage.objects.filter(pk=image.pk).update(is_main=is_main)
    for video in ExerciseVideo.objects.filter(exercise=replacement):
        is_main = video.uuid == preferred_video
        if video.is_main != is_main:
            ExerciseVideo.objects.filter(pk=video.pk).update(is_main=is_main)


def _file_readable(storage, name: str) -> bool:
    try:
        with storage.open(name) as media_file:
            media_file.read(1)
    except (OSError, ValueError):
        return False
    return True


def media_move_finished(move: dict) -> bool:
    """Whether a media move needs no further work."""
    return move.get('status') in ('done', 'skipped')


def _update_media_reference(
    model,
    pk: int,
    field_name: str,
    old_name: str,
    new_name: str,
) -> bool:
    with transaction.atomic():
        updated = model.objects.filter(pk=pk, **{field_name: old_name}).update(
            **{field_name: new_name}
        )
        if updated:
            return True
        current = model.objects.filter(pk=pk).values_list(field_name, flat=True).first()
    return current == new_name


def _cleanup_old_media_file(storage, old_name: str, moves: list[dict]) -> None:
    if not old_name or not storage.exists(old_name):
        return

    # wger
    from wger.exercises.models import (
        ExerciseImage,
        ExerciseVideo,
    )

    for move in moves:
        if (
            move.get('old_name') == old_name
            and not media_move_finished(move)
            and move.get('target_name') != old_name
        ):
            return
    if any(move.get('target_name') == old_name for move in moves):
        return
    if (
        ExerciseImage.objects.filter(image=old_name).exists()
        or ExerciseVideo.objects.filter(video=old_name).exists()
    ):
        return
    storage.delete(old_name)


def relocate_media_moves(job) -> None:
    """Move the files recorded in the merge plan and verify each reference."""
    # wger
    from wger.exercises.models import (
        ExerciseImage,
        ExerciseVideo,
    )

    moves = list((job.plan or {}).get('media', {}).get('moves', []))
    if not moves:
        return

    models = {
        'image': ExerciseImage,
        'video': ExerciseVideo,
    }

    for move in moves:
        if media_move_finished(move):
            continue

        model = models.get(move.get('model'))
        if model is None:
            move['status'] = 'failed'
            move['error'] = 'unknown media model'
            continue

        obj = model.objects.filter(pk=move.get('pk')).first()
        if obj is None:
            obj = model.objects.filter(uuid=move.get('uuid')).first()
        if obj is None:
            move['status'] = 'failed'
            move['error'] = 'media object no longer exists'
            continue

        field_name = move['field']
        field = getattr(obj, field_name)
        storage = field.storage
        current_name = field.name
        old_name = move.get('old_name', '')
        target_name = move.get('target_name', '')

        if not target_name:
            move['status'] = 'skipped'
            move['error'] = 'no file path'
            continue

        if current_name == target_name:
            if _file_readable(storage, target_name):
                move['status'] = 'done'
                move.pop('error', None)
                _cleanup_old_media_file(storage, old_name, moves)
            elif old_name and storage.exists(old_name):
                try:
                    with storage.open(old_name) as media_file:
                        storage.save(target_name, media_file)
                except (OSError, ValueError) as error:
                    move['status'] = 'failed'
                    move['error'] = str(error)
                else:
                    if _file_readable(storage, target_name):
                        move['status'] = 'done'
                        move.pop('error', None)
                        _cleanup_old_media_file(storage, old_name, moves)
                    else:
                        move['status'] = 'failed'
                        move['error'] = 'target file is not readable'
            else:
                move['status'] = 'skipped'
                move['error'] = 'source and target files are missing'
            continue

        if current_name != old_name:
            move['status'] = 'failed'
            move['error'] = 'reference changed during the merge'
            continue

        if not storage.exists(old_name):
            if storage.exists(target_name) and _file_readable(storage, target_name):
                if _update_media_reference(model, obj.pk, field_name, old_name, target_name):
                    move['status'] = 'done'
                    move.pop('error', None)
                else:
                    move['status'] = 'failed'
                    move['error'] = 'could not update the media reference'
            else:
                move['status'] = 'skipped'
                move['error'] = 'source and target files are missing'
            continue

        if not storage.exists(target_name):
            try:
                with storage.open(old_name) as media_file:
                    saved_name = storage.save(target_name, media_file)
            except (OSError, ValueError) as error:
                move['status'] = 'failed'
                move['error'] = str(error)
                continue
            target_name = saved_name
            move['target_name'] = target_name

        if not _file_readable(storage, target_name):
            move['status'] = 'failed'
            move['error'] = 'copied file is not readable'
            continue

        try:
            updated = _update_media_reference(model, obj.pk, field_name, old_name, target_name)
        except Exception as error:
            # The database still points to the source file and that file is
            # still in place, so the published reference remains readable.
            move['status'] = 'failed'
            move['error'] = str(error)
            continue

        if not updated:
            move['status'] = 'failed'
            move['error'] = 'could not update the media reference'
            continue

        move['status'] = 'done'
        move.pop('error', None)
        _cleanup_old_media_file(storage, old_name, moves)


def _save_job(job, status: str | None = None, error: str = '') -> None:
    if status is not None:
        job.status = status
    job.error = error
    job.save(update_fields=['plan', 'status', 'error', 'updated'])


def resume_merge(job):
    """Re-enter an unfinished merge from its stored plan."""
    # wger
    from wger.exercises.models import (
        Exercise,
        ExerciseMerge,
    )

    if job.status == ExerciseMerge.STATUS_COMPLETED:
        return job

    replacement = Exercise.objects.filter(uuid=job.replacement_uuid).first()
    if replacement is None:
        _save_job(job, ExerciseMerge.STATUS_FAILED, 'replacement exercise not found')
        return job

    source = Exercise.objects.filter(uuid=job.source_uuid).first()
    if source is not None:
        source.delete(
            replace_by=str(replacement.uuid),
            transfer_media=job.transfer_media,
            transfer_translations=job.transfer_translations,
        )
        job.refresh_from_db()
        return job

    try:
        # wger
        from wger.exercises.models.base import _relocate_media_files

        _relocate_media_files(job)
    except Exception as error:
        _save_job(job, ExerciseMerge.STATUS_MEDIA_PENDING, str(error))
        return job

    moves = (job.plan or {}).get('media', {}).get('moves', [])
    pending = [move for move in moves if not media_move_finished(move)]
    if pending:
        errors = '; '.join(move.get('error', 'pending') for move in pending if move.get('error'))
        _save_job(job, ExerciseMerge.STATUS_MEDIA_PENDING, errors)
    else:
        _save_job(job, ExerciseMerge.STATUS_COMPLETED)
    return job
