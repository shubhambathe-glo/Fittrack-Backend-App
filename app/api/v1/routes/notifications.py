# ==================== Notification Routes ====================
# File: app/api/v1/routes/notifications.py

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.api.deps import get_current_user, PaginationParams
from app.schemas.notification import NotificationResponse
from app.models import User, Notification
from app.api.responses import ResponseModel, PaginatedResponse

router = APIRouter(prefix="/notifications", tags=["Notifications"])


@router.get("", response_model=PaginatedResponse[NotificationResponse])
async def list_notifications(
    pagination: PaginationParams = Depends(),
    unread_only: bool = Query(False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    List the current user's in-app notifications (newest first).
    """
    query = db.query(Notification).filter(Notification.user_id == current_user.id)

    if unread_only:
        query = query.filter(Notification.read == False)  # noqa: E712

    total_items = query.count()
    notifications = (
        query.order_by(Notification.created_at.desc())
        .offset(pagination.skip)
        .limit(pagination.page_size)
        .all()
    )
    total_pages = (total_items + pagination.page_size - 1) // pagination.page_size

    return PaginatedResponse(
        success=True,
        data=[NotificationResponse.model_validate(n) for n in notifications],
        message="Notifications retrieved successfully",
        page=pagination.page,
        page_size=pagination.page_size,
        total_items=total_items,
        total_pages=total_pages
    )


@router.put("/{notification_id}/read", response_model=ResponseModel[NotificationResponse])
async def mark_notification_read(
    notification_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Mark a single notification as read.
    """
    notification = db.query(Notification).filter(
        Notification.id == notification_id,
        Notification.user_id == current_user.id,
    ).first()

    if not notification:
        raise HTTPException(status_code=404, detail="Notification not found")

    notification.read = True
    db.commit()
    db.refresh(notification)

    return ResponseModel(
        success=True,
        data=notification,
        message="Notification marked as read"
    )


@router.put("/read-all", response_model=ResponseModel[None])
async def mark_all_notifications_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Mark all the current user's notifications as read.
    """
    db.query(Notification).filter(
        Notification.user_id == current_user.id,
        Notification.read == False,  # noqa: E712
    ).update({"read": True}, synchronize_session=False)
    db.commit()

    return ResponseModel(
        success=True,
        data=None,
        message="All notifications marked as read"
    )
