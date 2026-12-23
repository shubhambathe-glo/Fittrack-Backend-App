# ==================== Goal Routes ====================
# File: app/api/v1/routes/goals.py

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from fastapi import Query
from typing import Optional
from datetime import datetime, timezone
from app.db.session import get_db
from app.api.deps import get_current_user, PaginationParams
from app.schemas import (
    GoalCreate, GoalUpdate, GoalResponse, GoalWithMilestonesResponse,
    GoalMilestoneCreate, GoalMilestoneUpdate, GoalMilestoneResponse,
    GoalProgressPointResponse
)
from app.models import User, Goal, GoalMilestone, GoalProgressPoint
from app.api.responses import ResponseModel, PaginatedResponse
from app.services.goal_progress import (
    initialize_goal_progress,
    trigger_goal_progress_recalc,
)

router = APIRouter(prefix="/goals", tags=["Goals"])


@router.post("", response_model=ResponseModel[GoalResponse])
async def create_goal(
    goal_data: GoalCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Create a new goal
    """
    if goal_data.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Cannot create goal for other users")
    
    goal = Goal(**goal_data.dict())
    db.add(goal)
    db.commit()
    db.refresh(goal)

    # Set progress_source / initial current_value based on the metric registry
    initialize_goal_progress(db, goal)
    db.commit()
    db.refresh(goal)

    from app.schemas import GoalResponse
    goal_response = GoalResponse.model_validate(goal)
    
    return ResponseModel(
        success=True,
        data=goal_response,
        message="Goal created successfully"
    )


@router.get("", response_model=PaginatedResponse[GoalWithMilestonesResponse])
async def list_goals(
    pagination: PaginationParams = Depends(),
    status: Optional[str] = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    query = db.query(Goal).filter(Goal.user_id == current_user.id)

    if status:
        query = query.filter(Goal.status == status)

    total_items = query.count()

    goals = (
        query.order_by(Goal.created_at.desc())
        .offset(pagination.skip)
        .limit(pagination.page_size)
        .all()
    )

    total_pages = (total_items + pagination.page_size - 1) // pagination.page_size

    return PaginatedResponse(
        success=True,
        data=[GoalWithMilestonesResponse.model_validate(goal) for goal in goals],  # MUST be list
        message="Goals retrieved successfully",
        page=pagination.page,
        page_size=pagination.page_size,
        total_items=total_items,
        total_pages=total_pages
    )


@router.get("/metric-types", response_model=ResponseModel[list])
async def list_metric_types_endpoint(
    current_user: User = Depends(get_current_user),
):
    """
    List auto-trackable metric types (for the goal-creation UI).

    Any metric_type not listed here is manual — the progress engine never
    touches it. NOTE: declared before /{goal_id} so "metric-types" is not
    captured as a goal id.
    """
    from app.services.goal_progress import list_metric_types as registry_list
    return ResponseModel(
        success=True,
        data=registry_list(),
        message="Metric types retrieved successfully"
    )


@router.get("/{goal_id}", response_model=ResponseModel[GoalWithMilestonesResponse])
async def get_goal(
    goal_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get goal with milestones
    """
    goal = db.query(Goal).filter(Goal.id == goal_id).first()
    
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")
    
    if goal.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    return ResponseModel(
        success=True,
        data=goal,
        message="Goal retrieved successfully"
    )


@router.put("/{goal_id}", response_model=ResponseModel[GoalResponse])
async def update_goal(
    goal_id: int,
    goal_data: GoalUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update goal
    """
    goal = db.query(Goal).filter(Goal.id == goal_id).first()
    
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")
    
    if goal.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    update_data = goal_data.dict(exclude_unset=True)
    for field, value in update_data.items():
        setattr(goal, field, value)
    
    db.commit()
    db.refresh(goal)
    
    # Metric type / target may have changed — recalc this user's goals
    # (failure-isolated, no-op for manual metric types)
    trigger_goal_progress_recalc(db, current_user.id)
    db.refresh(goal)
    
    return ResponseModel(
        success=True,
        data=goal,
        message="Goal updated successfully"
    )


@router.delete("/{goal_id}", response_model=ResponseModel[None])
async def delete_goal(
    goal_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Delete goal
    """
    goal = db.query(Goal).filter(Goal.id == goal_id).first()
    
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")
    
    if goal.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    db.delete(goal)
    db.commit()
    
    return ResponseModel(
        success=True,
        data=None,
        message="Goal deleted successfully"
    )


@router.post("/{goal_id}/milestones", response_model=ResponseModel[GoalMilestoneResponse])
async def add_milestone(
    goal_id: int,
    milestone_data: GoalMilestoneCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Add milestone to goal
    """
    goal = db.query(Goal).filter(Goal.id == goal_id).first()
    
    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")
    
    if goal.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    milestone = GoalMilestone(**milestone_data.dict())
    db.add(milestone)
    db.commit()
    db.refresh(milestone)
    
    return ResponseModel(
        success=True,
        data=milestone,
        message="Milestone added successfully"
    )


@router.put("/{goal_id}/milestones/{milestone_id}", response_model=ResponseModel[GoalMilestoneResponse])
async def update_milestone(
    goal_id: int,
    milestone_id: int,
    milestone_data: GoalMilestoneUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update a milestone (e.g. mark as achieved)
    """
    goal = db.query(Goal).filter(Goal.id == goal_id).first()

    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")

    if goal.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")

    milestone = db.query(GoalMilestone).filter(
        GoalMilestone.id == milestone_id,
        GoalMilestone.goal_id == goal_id
    ).first()

    if not milestone:
        raise HTTPException(status_code=404, detail="Milestone not found")

    update_data = milestone_data.dict(exclude_unset=True)

    if 'achieved' in update_data:
        if update_data['achieved'] and not milestone.achieved:
            milestone.achieved_at = datetime.now(timezone.utc)
            milestone.achieved_by = "manual"
        elif not update_data['achieved']:
            milestone.achieved_at = None
            milestone.achieved_by = None

    for field, value in update_data.items():
        setattr(milestone, field, value)

    db.commit()
    db.refresh(milestone)

    return ResponseModel(
        success=True,
        data=milestone,
        message="Milestone updated successfully"
    )


@router.get("/{goal_id}/progress-history", response_model=PaginatedResponse[GoalProgressPointResponse])
async def get_goal_progress_history(
    goal_id: int,
    pagination: PaginationParams = Depends(),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Chronological progress data points for a goal (chart data).

    Includes the synthetic baseline point at goal start_date, then one point
    per contributing workout/measurement, ordered by recorded_at ASC.
    """
    goal = db.query(Goal).filter(Goal.id == goal_id).first()

    if not goal:
        raise HTTPException(status_code=404, detail="Goal not found")

    if goal.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")

    query = db.query(GoalProgressPoint).filter(
        GoalProgressPoint.goal_id == goal_id
    ).order_by(GoalProgressPoint.recorded_at.asc())

    total_items = query.count()
    points = query.offset(pagination.skip).limit(pagination.page_size).all()
    total_pages = (total_items + pagination.page_size - 1) // pagination.page_size

    return PaginatedResponse(
        success=True,
        data=[GoalProgressPointResponse.model_validate(p) for p in points],
        message="Goal progress history retrieved successfully",
        page=pagination.page,
        page_size=pagination.page_size,
        total_items=total_items,
        total_pages=total_pages
    )
