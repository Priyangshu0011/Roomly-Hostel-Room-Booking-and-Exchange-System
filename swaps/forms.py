from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Count

from rooms.access import rooms_visible_to_student
from rooms.models import Room
from .models import ExchangeRequest, PolicyRule
from .services import validate_request


class RoomAvailabilitySelectMultiple(forms.SelectMultiple):
    def create_option(self, name, value, label, selected, index, subindex=None, attrs=None):
        option = super().create_option(
            name,
            value,
            label,
            selected,
            index,
            subindex=subindex,
            attrs=attrs,
        )
        room = getattr(value, 'instance', None)
        if room is not None and hasattr(room, 'occupant_count'):
            occupancy = room.occupant_count
            option['attrs']['data-occupancy'] = occupancy
            option['attrs']['data-capacity'] = room.capacity
            if self.hide_full_rooms and occupancy >= room.capacity:
                option['attrs']['hidden'] = True
        return option


class ExchangeRequestForm(forms.Form):
    request_type = forms.ChoiceField(
        choices=ExchangeRequest.RequestType.choices,
        initial=ExchangeRequest.RequestType.TRANSFER,
        required=False,
        widget=forms.RadioSelect(attrs={'class': 'workflow-options'}),
        label='Request workflow',
        help_text=(
            'A staged transfer is reviewed directly by the source and destination blocks; it does not '
            'create an exchange proposal. Reciprocal exchanges use matching, participant acceptance, '
            'then warden approval.'
        ),
    )
    preferred_rooms = forms.ModelMultipleChoiceField(
        queryset=Room.objects.none(),
        widget=RoomAvailabilitySelectMultiple(attrs={
            'class': 'field-control multi-select',
            'size': 7,
            'data-room-availability-filter': '',
        }),
        label='Preferred destination rooms',
        help_text='Choose rooms in the order you prefer. You will only move if everyone in a proposed exchange accepts and an authorised warden approves it.',
    )
    reason = forms.CharField(
        max_length=500,
        required=False,
        widget=forms.Textarea(attrs={
            'class': 'field-control',
            'rows': 3,
            'placeholder': 'Optional: briefly explain your request.',
        }),
        label='Reason (optional)',
    )

    def __init__(self, *args, user, instance=None, **kwargs):
        self.user = user
        self.instance = instance
        super().__init__(*args, **kwargs)
        profile = getattr(user, 'student_profile', None)
        rooms = Room.objects.filter(is_verified=True, is_active=True).select_related('block')
        if profile and profile.current_room_id:
            rooms = rooms.exclude(pk=profile.current_room_id)
        if profile:
            rooms = rooms_visible_to_student(rooms, profile)
        self.fields['preferred_rooms'].help_text = (
            f'Choose up to {PolicyRule.current().max_preferences if PolicyRule.current() else 5} '
            'verified rooms as destinations. Staged transfers show only rooms with available capacity; '
            'reciprocal exchanges can include occupied rooms.'
        )
        selected_request_type = (
            self.data.get(self.add_prefix('request_type'))
            if self.is_bound
            else instance.request_type if instance is not None
            else self.fields['request_type'].initial
        )
        if not selected_request_type and instance is not None:
            selected_request_type = instance.request_type
        if not selected_request_type:
            selected_request_type = self.fields['request_type'].initial
        self.fields['preferred_rooms'].widget.hide_full_rooms = (
            selected_request_type == ExchangeRequest.RequestType.TRANSFER
        )
        rooms = rooms.annotate(occupant_count=Count('occupants'))
        self.fields['preferred_rooms'].queryset = rooms.order_by('block__name', 'room_number')
        if instance is not None:
            self.fields['request_type'].initial = instance.request_type
            self.fields['request_type'].disabled = True
        if instance is not None and not self.is_bound:
            self.initial['preferred_rooms'] = list(
                instance.preferences.order_by('priority').values_list('room_id', flat=True)
            )
            self.initial['reason'] = instance.reason

    def clean_request_type(self):
        request_type = self.cleaned_data.get('request_type') or ExchangeRequest.RequestType.TRANSFER
        if request_type not in ExchangeRequest.RequestType.values:
            raise ValidationError('Choose a valid request workflow.')
        return request_type

    def clean_preferred_rooms(self):
        rooms = list(self.cleaned_data['preferred_rooms'])
        profile = getattr(self.user, 'student_profile', None)
        if not profile:
            raise ValidationError('A student profile is required to request an exchange.')
        if self.instance is None and ExchangeRequest.objects.filter(
            requester=profile,
            status__in=(
                ExchangeRequest.Status.OPEN,
                ExchangeRequest.Status.MATCHED,
                ExchangeRequest.Status.RELEASE_APPROVED,
            ),
        ).exists():
            raise ValidationError('You already have an active exchange request.')
        if self.cleaned_data.get(
            'request_type',
            ExchangeRequest.RequestType.TRANSFER,
        ) == ExchangeRequest.RequestType.TRANSFER:
            full_rooms = [
                room for room in rooms
                if room.occupant_count >= room.capacity
            ]
            if full_rooms:
                full_room_names = ', '.join(
                    f'{room.block.name} {room.room_number}'
                    for room in full_rooms
                )
                raise ValidationError(
                    f'These rooms no longer have available capacity: {full_room_names}. '
                    'Refresh the page and choose another room.'
                )
        reasons = validate_request(profile, rooms)
        if reasons:
            raise ValidationError(reasons)
        return rooms
