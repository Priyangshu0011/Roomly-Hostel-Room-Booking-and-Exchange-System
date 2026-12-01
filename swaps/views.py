from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Avg, Count, DurationField, ExpressionWrapper, F, Q
from django.http import Http404
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from django.utils import timezone

from accounts.models import StudentProfile, WardenAssignment
from rooms.models import HostelBlock, Room
from .forms import ExchangeRequestForm
from .models import (
    Approval,
    ExchangeProposal,
    ExchangeRequest,
    PolicyRule,
    ProposalParticipant,
    TransferRecord,
    TransferRequestReview,
)
from .permissions import (
    CHIEF_WARDEN_GROUP,
    DEAN_GROUP,
    HOSTEL_ADMIN_GROUP,
    WARDEN_GROUP,
    can_approve_proposal,
    can_review_transfer_request_in_block,
    can_review_transfer_requests,
    can_view_analytics,
    has_role,
)
from .services import (
    approve_proposal,
    create_exchange_request,
    create_matching_proposals,
    edit_exchange_request,
    respond_to_proposal,
    review_transfer_request,
    withdraw_exchange_request,
)


def _profile_for(user):
    profile, _ = StudentProfile.objects.get_or_create(user=user)
    return profile


def _show_validation_error(request, error):
    messages.error(request, ' '.join(error.messages))


@login_required(login_url='accounts:login')
def create_exchange_request_view(request):
    profile = _profile_for(request.user)
    if not profile.current_room_id:
        messages.error(request, 'A room allocation is required before requesting an exchange.')
        return redirect('accounts:dashboard')
    form = ExchangeRequestForm(
        request.POST or None,
        user=request.user,
    )
    if request.method == 'POST' and form.is_valid():
        try:
            exchange_request = create_exchange_request(
                profile.pk,
                form.cleaned_data['preferred_rooms'],
                form.cleaned_data['reason'],
                request.user,
                request_type=form.cleaned_data['request_type'],
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, 'Your request is now active.')
            return redirect('swaps:request_detail', request_id=exchange_request.pk)
    return render(request, 'swaps/create_swap.html', {
        'form': form,
        'profile': profile,
        'policy': PolicyRule.current(),
    })


@login_required(login_url='accounts:login')
def my_exchange_requests_view(request):
    profile = _profile_for(request.user)
    exchange_requests = ExchangeRequest.objects.filter(
        requester=profile,
    ).prefetch_related('preferences__room__block').order_by('-created_at')
    participations = ProposalParticipant.objects.filter(
        student=profile,
    ).select_related('proposal').order_by('-proposal__created_at')
    return render(request, 'swaps/my_swaps.html', {
        'profile': profile,
        'exchange_requests': exchange_requests,
        'participations': participations,
    })


@login_required(login_url='accounts:login')
def exchange_request_detail_view(request, request_id):
    profile = _profile_for(request.user)
    exchange_request = get_object_or_404(
        ExchangeRequest.objects.select_related(
            'from_room__block',
        ).prefetch_related(
            'preferences__room__block',
            'transfer_reviews__block',
            'transfer_reviews__approver',
        ),
        pk=request_id,
        requester=profile,
    )
    return render(request, 'swaps/request_detail.html', {
        'exchange_request': exchange_request,
        'participations': exchange_request.proposal_participations.select_related(
            'proposal',
            'proposal__approval__approver',
        ),
    })


@login_required(login_url='accounts:login')
def edit_exchange_request_view(request, request_id):
    profile = _profile_for(request.user)
    exchange_request = get_object_or_404(
        ExchangeRequest,
        pk=request_id,
        requester=profile,
    )
    if exchange_request.status != ExchangeRequest.Status.OPEN:
        messages.error(request, 'Only open requests can be edited.')
        return redirect('swaps:request_detail', request_id=exchange_request.pk)
    form = ExchangeRequestForm(
        request.POST or None,
        user=request.user,
        instance=exchange_request,
    )
    if request.method == 'POST' and form.is_valid():
        try:
            edit_exchange_request(
                exchange_request.pk,
                profile.pk,
                form.cleaned_data['preferred_rooms'],
                form.cleaned_data['reason'],
                request.user,
            )
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, 'Your exchange request was updated.')
            return redirect('swaps:request_detail', request_id=exchange_request.pk)
    return render(request, 'swaps/create_swap.html', {
        'form': form,
        'profile': profile,
        'exchange_request': exchange_request,
        'policy': PolicyRule.current(),
    })


@login_required(login_url='accounts:login')
@require_POST
def withdraw_exchange_request_view(request, request_id):
    profile = _profile_for(request.user)
    get_object_or_404(ExchangeRequest, pk=request_id, requester=profile)
    try:
        withdraw_exchange_request(request_id, profile.pk, request.user)
    except ValidationError as error:
        _show_validation_error(request, error)
    else:
        messages.success(request, 'Your exchange request was withdrawn.')
    return redirect('swaps:list')


@login_required(login_url='accounts:login')
@require_POST
def run_matching_view(request):
    if not has_role(request.user, CHIEF_WARDEN_GROUP):
        raise PermissionDenied

    proposals = create_matching_proposals(requested_by=request.user)
    if proposals:
        messages.success(
            request,
            f'{len(proposals)} reciprocal exchange proposal(s) created. '
            'Each student must accept from their Proposals page before a warden can approve.',
        )
    else:
        messages.info(request, 'No eligible reciprocal exchanges are currently ready to form a proposal.')
    return redirect('accounts:dashboard')


@login_required(login_url='accounts:login')
def proposal_list_view(request):
    profile = _profile_for(request.user)
    proposals = ExchangeProposal.objects.filter(
        participants__student=profile,
    ).distinct().select_related(
        'approval__approver',
    ).prefetch_related(
        'participants__student__user',
        'participants__from_room__block',
        'participants__to_room__block',
    ).order_by('-created_at')
    return render(request, 'swaps/proposals.html', {'proposals': proposals})


@login_required(login_url='accounts:login')
@require_POST
def respond_to_proposal_view(request, proposal_id):
    profile = _profile_for(request.user)
    get_object_or_404(ExchangeProposal, pk=proposal_id)
    decision = request.POST.get('decision')
    if decision not in ('accept', 'decline'):
        messages.error(request, 'Choose accept or decline for this proposal.')
        return redirect('swaps:proposals')
    try:
        proposal = respond_to_proposal(
            proposal_id,
            profile.pk,
            decision == 'accept',
            request.user,
            request.POST.get('remarks', ''),
        )
    except ExchangeProposal.DoesNotExist as error:
        raise Http404 from error
    except ValidationError as error:
        _show_validation_error(request, error)
    else:
        if proposal.status == ExchangeProposal.Status.AWAITING_APPROVAL:
            messages.success(request, 'Every participant has accepted. The proposal is now in the warden approval queue.')
        elif proposal.status == ExchangeProposal.Status.DECLINED:
            messages.info(request, 'The proposal was declined. No room allocations were changed.')
        else:
            messages.success(request, 'Your response has been recorded.')
    return redirect('swaps:proposals')


def _approval_queryset():
    return ExchangeProposal.objects.filter(
        status=ExchangeProposal.Status.AWAITING_APPROVAL,
    ).prefetch_related(
        'participants__student__user',
        'participants__exchange_request',
        'participants__from_room__block',
        'participants__to_room__block',
    )


def _transfer_review_queue(user):
    global_reviewer = (
        user.is_superuser
        or has_role(user, CHIEF_WARDEN_GROUP)
        or has_role(user, DEAN_GROUP)
    )
    requests = ExchangeRequest.objects.filter(
        request_type=ExchangeRequest.RequestType.TRANSFER,
        status__in=(
            ExchangeRequest.Status.OPEN,
            ExchangeRequest.Status.RELEASE_APPROVED,
        ),
        expires_at__gt=timezone.now(),
    ).select_related(
        'requester__user',
        'from_room__block',
    ).prefetch_related(
        'preferences__room__block',
        'transfer_reviews__block',
    ).order_by('created_at', 'pk')
    if not global_reviewer:
        assigned_block_ids = WardenAssignment.objects.filter(
            user=user,
        ).values_list('block_id', flat=True)
        requests = requests.filter(
            Q(
                status=ExchangeRequest.Status.OPEN,
                from_room__block_id__in=assigned_block_ids,
            )
            | Q(
                status=ExchangeRequest.Status.RELEASE_APPROVED,
                preferences__room__block_id__in=assigned_block_ids,
            )
        ).distinct()

    reviews = []
    for exchange_request in requests:
        destination_blocks = {}
        for preference in exchange_request.preferences.all():
            destination_blocks[preference.room.block_id] = preference.room.block
        reviewed_acceptance_block_ids = {
            review.block_id
            for review in exchange_request.transfer_reviews.all()
            if review.stage == TransferRequestReview.Stage.ACCEPTANCE
        }

        if exchange_request.status == ExchangeRequest.Status.OPEN:
            block = exchange_request.from_room.block
            if can_review_transfer_request_in_block(user, block.pk):
                if block.pk in destination_blocks and block.pk not in reviewed_acceptance_block_ids:
                    available_rooms = list(Room.objects.filter(
                        request_preferences__exchange_request=exchange_request,
                        block_id=block.pk,
                        is_active=True,
                        is_verified=True,
                    ).annotate(
                        occupant_count=Count('occupants'),
                    ).filter(
                        occupant_count__lt=F('capacity'),
                    ).order_by('room_number').distinct())
                    reviews.append({
                        'exchange_request': exchange_request,
                        'stage': TransferRequestReview.Stage.ACCEPTANCE,
                        'block': block,
                        'available_rooms': available_rooms,
                        'same_block_move': True,
                    })
                has_other_block_preferences = any(
                    block_id != block.pk for block_id in destination_blocks
                )
                release_already_reviewed = any(
                    review.stage == TransferRequestReview.Stage.RELEASE
                    and review.block_id == block.pk
                    for review in exchange_request.transfer_reviews.all()
                )
                if has_other_block_preferences and not release_already_reviewed:
                    reviews.append({
                        'exchange_request': exchange_request,
                        'stage': TransferRequestReview.Stage.RELEASE,
                        'block': block,
                        'available_rooms': (),
                    })
            continue

        for block_id, block in destination_blocks.items():
            if (
                block_id in reviewed_acceptance_block_ids
                or not can_review_transfer_request_in_block(user, block_id)
            ):
                continue
            available_rooms = list(Room.objects.filter(
                request_preferences__exchange_request=exchange_request,
                block_id=block_id,
                is_active=True,
                is_verified=True,
            ).annotate(
                occupant_count=Count('occupants'),
            ).filter(
                occupant_count__lt=F('capacity'),
            ).order_by('room_number').distinct())
            reviews.append({
                'exchange_request': exchange_request,
                'stage': TransferRequestReview.Stage.ACCEPTANCE,
                'block': block,
                'available_rooms': available_rooms,
                'same_block_move': block_id == exchange_request.from_room.block_id,
            })
    return reviews


@login_required(login_url='accounts:login')
def transfer_approval_queue_view(request):
    if not can_review_transfer_requests(request.user):
        raise PermissionDenied
    return render(request, 'swaps/transfer_approval_queue.html', {
        'reviews': _transfer_review_queue(request.user),
    })


@login_required(login_url='accounts:login')
@require_POST
def review_transfer_request_view(request, request_id):
    exchange_request = get_object_or_404(ExchangeRequest, pk=request_id)
    block_id = request.POST.get('block_id', '')
    try:
        block_id = int(block_id)
    except (TypeError, ValueError):
        messages.error(request, 'Choose a valid hostel block for this review.')
        return redirect('swaps:transfer_approval_queue')
    destination_room_id = request.POST.get('destination_room') or None
    try:
        review_transfer_request(
            exchange_request.pk,
            request.user,
            request.POST.get('stage', ''),
            block_id,
            request.POST.get('decision', ''),
            request.POST.get('remarks', ''),
            destination_room_id,
        )
    except PermissionDenied:
        raise
    except ExchangeRequest.DoesNotExist as error:
        raise Http404 from error
    except ValidationError as error:
        _show_validation_error(request, error)
    else:
        messages.success(request, 'Your transfer review has been recorded.')
    return redirect('swaps:transfer_approval_queue')


@login_required(login_url='accounts:login')
def approval_queue_view(request):
    if not request.user.has_perm('swaps.review_exchangeproposal'):
        raise PermissionDenied
    proposals = list(_approval_queryset())
    proposals = [proposal for proposal in proposals if can_approve_proposal(request.user, proposal)]
    return render(request, 'swaps/approval_queue.html', {'proposals': proposals})


@login_required(login_url='accounts:login')
def decision_history_view(request):
    can_view_proposal_history = (
        request.user.has_perm('swaps.review_exchangeproposal')
        or request.user.has_perm('swaps.view_approval')
    )
    can_view_transfer_history = (
        can_review_transfer_requests(request.user)
        or request.user.has_perm('swaps.view_transferrequestreview')
    )
    if not (can_view_proposal_history or can_view_transfer_history):
        raise PermissionDenied

    global_reviewer = (
        request.user.is_superuser
        or has_role(request.user, CHIEF_WARDEN_GROUP)
        or has_role(request.user, DEAN_GROUP)
        or has_role(request.user, HOSTEL_ADMIN_GROUP)
    )
    approvals = Approval.objects.select_related(
        'approver',
        'proposal',
    ).prefetch_related(
        'proposal__participants__student__user',
        'proposal__participants__from_room__block',
        'proposal__participants__to_room__block',
    ).order_by('-decided_at', '-pk')
    transfer_reviews = TransferRequestReview.objects.select_related(
        'approver',
        'exchange_request__requester__user',
        'exchange_request__from_room__block',
        'block',
        'destination_room__block',
    ).order_by('-decided_at', '-pk')

    if not global_reviewer:
        approvals = approvals.filter(approver=request.user)
        transfer_reviews = transfer_reviews.filter(approver=request.user)
    if not can_view_proposal_history:
        approvals = approvals.none()
    if not can_view_transfer_history:
        transfer_reviews = transfer_reviews.none()

    approval_page = Paginator(approvals, 50).get_page(request.GET.get('approval_page'))
    transfer_review_page = Paginator(transfer_reviews, 50).get_page(
        request.GET.get('transfer_page'),
    )
    return render(request, 'swaps/decision_history.html', {
        'approvals': approval_page,
        'transfer_reviews': transfer_review_page,
        'global_reviewer': global_reviewer,
    })


@login_required(login_url='accounts:login')
@require_POST
def approve_proposal_view(request, proposal_id):
    get_object_or_404(ExchangeProposal, pk=proposal_id)
    decision = request.POST.get('decision')
    try:
        proposal = approve_proposal(
            proposal_id,
            request.user,
            decision,
            request.POST.get('remarks', ''),
        )
    except PermissionDenied:
        raise
    except ExchangeProposal.DoesNotExist as error:
        raise Http404 from error
    except ValidationError as error:
        _show_validation_error(request, error)
        return redirect('swaps:approval_queue')
    if proposal.status == ExchangeProposal.Status.EXECUTED:
        messages.success(request, f'Exchange completed. Transfer record {proposal.transfer_record.transfer_id} was created.')
    else:
        messages.info(request, 'The proposal was rejected and no room allocations were changed.')
    return redirect('swaps:approval_queue')


@login_required(login_url='accounts:login')
def transfer_list_view(request):
    profile = _profile_for(request.user)
    transfers = TransferRecord.objects.filter(
        proposal__participants__student=profile,
    ).distinct().prefetch_related('proposal__participants__from_room__block', 'proposal__participants__to_room__block')
    return render(request, 'swaps/transfers.html', {'transfers': transfers})


@login_required(login_url='accounts:login')
def transfer_detail_view(request, transfer_id):
    profile = _profile_for(request.user)
    transfer = get_object_or_404(
        TransferRecord.objects.select_related('proposal'),
        transfer_id=transfer_id,
        proposal__participants__student=profile,
    )
    participants = transfer.proposal.participants.select_related(
        'student__user',
        'from_room__block',
        'to_room__block',
    )
    return render(request, 'swaps/transfer_detail.html', {
        'transfer': transfer,
        'participants': participants,
    })


@login_required(login_url='accounts:login')
def analytics_view(request):
    if not can_view_analytics(request.user):
        raise PermissionDenied
    period = request.GET.get('period', '30')
    if period not in {'30', '90', '365', 'all'}:
        period = '30'
    period_start = (
        timezone.now() - timedelta(days=int(period))
        if period != 'all'
        else None
    )
    requests = ExchangeRequest.objects.all()
    proposals = ExchangeProposal.objects.all()
    approval_records = Approval.objects.all()
    if period_start:
        requests = requests.filter(created_at__gte=period_start)
        proposals = proposals.filter(created_at__gte=period_start)
        approval_records = approval_records.filter(decided_at__gte=period_start)
    completed = proposals.filter(status=ExchangeProposal.Status.EXECUTED)
    completed_count = completed.count() + requests.filter(
        request_type=ExchangeRequest.RequestType.TRANSFER,
        status=ExchangeRequest.Status.COMPLETED,
    ).count()
    request_count = requests.count()
    exchange_requests = requests.filter(
        request_type=ExchangeRequest.RequestType.EXCHANGE,
    )
    exchange_request_count = exchange_requests.count()
    matched_requests = ProposalParticipant.objects.filter(
        exchange_request__in=exchange_requests,
    )
    if period_start:
        matched_requests = matched_requests.filter(proposal__created_at__gte=period_start)
    matched_request_count = matched_requests.values('exchange_request_id').distinct().count()
    average_duration = completed.filter(resolved_at__isnull=False).aggregate(
        value=Avg(ExpressionWrapper(
            F('resolved_at') - F('created_at'),
            output_field=DurationField(),
        ))
    )['value']
    range_filter = Q()
    completed_range_filter = Q(
        rooms__proposal_departures__proposal__transfer_record__isnull=False,
    )
    if period_start:
        range_filter = Q(rooms__outgoing_exchange_requests__created_at__gte=period_start)
        completed_range_filter &= Q(
            rooms__proposal_departures__proposal__transfer_record__completed_at__gte=period_start,
        )
    preference_filter = Q()
    if period_start:
        preference_filter = Q(request_preferences__exchange_request__created_at__gte=period_start)
    return render(request, 'swaps/analytics.html', {
        'request_count': request_count,
        'exchange_request_count': exchange_request_count,
        'matched_request_count': matched_request_count,
        'match_rate': (
            round(matched_request_count * 100 / exchange_request_count, 1)
            if exchange_request_count else 0
        ),
        'open_count': requests.filter(status=ExchangeRequest.Status.OPEN).count(),
        'proposal_count': proposals.count(),
        'completed_count': completed_count,
        'average_duration': average_duration,
        'period': period,
        'blocks': HostelBlock.objects.annotate(
            request_count=Count(
                'rooms__outgoing_exchange_requests',
                filter=range_filter,
                distinct=True,
            ),
            transfer_count=Count(
                'rooms__proposal_departures__proposal__transfer_record',
                filter=completed_range_filter,
                distinct=True,
            ),
        ).order_by('name'),
        'most_requested_rooms': Room.objects.annotate(
            request_count=Count(
                'request_preferences',
                filter=preference_filter,
                distinct=True,
            ),
        ).filter(request_count__gt=0).select_related('block').order_by('-request_count')[:10],
        'warden_patterns': approval_records.values(
            'approver__username',
        ).annotate(
            approved_count=Count('pk', filter=Q(decision=Approval.Decision.APPROVED)),
            rejected_count=Count('pk', filter=Q(decision=Approval.Decision.REJECTED)),
        ).order_by('approver__username'),
    })
