# ==================== Workout Routes ====================
# File: app/api/v1/routes/workouts.py

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from datetime import datetime
from typing import Optional
from app.db.session import get_db
from app.api.deps import get_current_user, PaginationParams
from app.schemas.workout import (
    WorkoutCreate, WorkoutUpdate, WorkoutResponse, WorkoutWithExercisesResponse,
    WorkoutCreateWithExercises,
    StrengthExerciseCreate, StrengthExerciseResponse, StrengthExerciseUpdate,
    CardioActivityCreate, CardioActivityResponse, CardioActivityUpdate
)
from app.models import User, Workout, StrengthExercise, CardioActivity
from app.api.responses import ResponseModel, PaginatedResponse
from app.services.goal_progress import trigger_goal_progress_recalc

router = APIRouter(prefix="/workouts", tags=["Workouts"])


@router.post("", response_model=ResponseModel[WorkoutResponse])
async def create_workout(
    workout_data: WorkoutCreateWithExercises,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Create a new workout with optional nested exercises and activities
    """
    # Tenant isolation: Ensure workout is created for current user
    if workout_data.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Cannot create workout for other users")
    
    # Exclude nested lists — they are persisted via relationships below
    workout_fields = workout_data.dict(exclude={"strength_exercises", "cardio_activities"})
    workout = Workout(**workout_fields)
    
    # Attach nested strength exercises
    for exercise in workout_data.strength_exercises:
        workout.strength_exercises.append(
            StrengthExercise(**exercise.dict())
        )
    
    # Attach nested cardio activities
    for activity in workout_data.cardio_activities:
        workout.cardio_activities.append(
            CardioActivity(**activity.dict())
        )
    
    db.add(workout)
    db.commit()
    db.refresh(workout)
    
    # Automated goal progress: recalc after commit (failure-isolated)
    trigger_goal_progress_recalc(db, current_user.id)
    
    return ResponseModel(
        success=True,
        data=workout,
        message="Workout created successfully"
    )


@router.get("", response_model=PaginatedResponse[WorkoutResponse])
async def list_workouts(
    pagination: PaginationParams = Depends(),
    workout_type: Optional[str] = Query(None),
    from_date: Optional[datetime] = Query(None),
    to_date: Optional[datetime] = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    List user's workouts with filters and pagination
    """
    query = db.query(Workout).filter(Workout.user_id == current_user.id)
    
    # Apply filters
    if workout_type:
        query = query.filter(Workout.workout_type == workout_type)
    if from_date:
        query = query.filter(Workout.workout_datetime >= from_date)
    if to_date:
        query = query.filter(Workout.workout_datetime <= to_date)
    
    # Get total count
    total_items = query.count()
    
    # Apply pagination
    workouts = query.order_by(Workout.workout_datetime.desc())\
        .offset(pagination.skip)\
        .limit(pagination.page_size)\
        .all()
    
    total_pages = (total_items + pagination.page_size - 1) // pagination.page_size
    
    return PaginatedResponse(
        success=True,
        data=workouts,
        message="Workouts retrieved successfully",
        page=pagination.page,
        page_size=pagination.page_size,
        total_items=total_items,
        total_pages=total_pages
    )


@router.get("/{workout_id}", response_model=ResponseModel[WorkoutWithExercisesResponse])
async def get_workout(
    workout_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get workout details with exercises
    """
    workout = db.query(Workout).filter(Workout.id == workout_id).first()
    
    if not workout:
        raise HTTPException(status_code=404, detail="Workout not found")
    
    # Tenant isolation check
    if workout.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    return ResponseModel(
        success=True,
        data=workout,
        message="Workout retrieved successfully"
    )


@router.put("/{workout_id}", response_model=ResponseModel[WorkoutResponse])
async def update_workout(
    workout_id: int,
    workout_data: WorkoutUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update workout
    """
    workout = db.query(Workout).filter(Workout.id == workout_id).first()
    
    if not workout:
        raise HTTPException(status_code=404, detail="Workout not found")
    
    # Tenant isolation check
    if workout.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    update_data = workout_data.dict(exclude_unset=True)
    for field, value in update_data.items():
        setattr(workout, field, value)
    
    db.commit()
    db.refresh(workout)
    
    # Automated goal progress: recalc after commit (failure-isolated)
    trigger_goal_progress_recalc(db, current_user.id)
    
    return ResponseModel(
        success=True,
        data=workout,
        message="Workout updated successfully"
    )


@router.delete("/{workout_id}", response_model=ResponseModel[None])
async def delete_workout(
    workout_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Delete workout
    """
    workout = db.query(Workout).filter(Workout.id == workout_id).first()
    
    if not workout:
        raise HTTPException(status_code=404, detail="Workout not found")
    
    # Tenant isolation check
    if workout.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    db.delete(workout)
    db.commit()
    
    # Automated goal progress: recalc after commit (failure-isolated)
    trigger_goal_progress_recalc(db, current_user.id)
    
    return ResponseModel(
        success=True,
        data=None,
        message="Workout deleted successfully"
    )


@router.post("/{workout_id}/strength-exercises", response_model=ResponseModel[StrengthExerciseResponse])
async def add_strength_exercise(
    workout_id: int,
    exercise_data: StrengthExerciseCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Add strength exercise to workout
    """
    workout = db.query(Workout).filter(Workout.id == workout_id).first()
    
    if not workout:
        raise HTTPException(status_code=404, detail="Workout not found")
    
    # Tenant isolation check
    if workout.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    exercise = StrengthExercise(**exercise_data.dict())
    exercise.workout_id = workout_id  # path is authoritative
    db.add(exercise)
    db.commit()
    db.refresh(exercise)
    
    # Automated goal progress: recalc after commit (failure-isolated)
    trigger_goal_progress_recalc(db, current_user.id)
    
    return ResponseModel(
        success=True,
        data=exercise,
        message="Strength exercise added successfully"
    )


@router.post("/{workout_id}/cardio-activities", response_model=ResponseModel[CardioActivityResponse])
async def add_cardio_activity(
    workout_id: int,
    activity_data: CardioActivityCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Add cardio activity to workout
    """
    workout = db.query(Workout).filter(Workout.id == workout_id).first()
    
    if not workout:
        raise HTTPException(status_code=404, detail="Workout not found")
    
    # Tenant isolation check
    if workout.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    activity = CardioActivity(**activity_data.dict())
    activity.workout_id = workout_id  # path is authoritative
    db.add(activity)
    db.commit()
    db.refresh(activity)
    
    # Automated goal progress: recalc after commit (failure-isolated)
    trigger_goal_progress_recalc(db, current_user.id)
    
    return ResponseModel(
        success=True,
        data=activity,
        message="Cardio activity added successfully"
    )


@router.put("/{workout_id}/strength-exercises/{exercise_id}", response_model=ResponseModel[StrengthExerciseResponse])
async def update_strength_exercise(
    workout_id: int,
    exercise_id: int,
    exercise_data: StrengthExerciseUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update a strength exercise belonging to a workout
    """
    workout = db.query(Workout).filter(Workout.id == workout_id).first()
    
    if not workout:
        raise HTTPException(status_code=404, detail="Workout not found")
    
    # Tenant isolation check
    if workout.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    exercise = db.query(StrengthExercise).filter(StrengthExercise.id == exercise_id).first()
    
    if not exercise or exercise.workout_id != workout_id:
        raise HTTPException(status_code=404, detail="Strength exercise not found")
    
    update_data = exercise_data.dict(exclude_unset=True)
    for field, value in update_data.items():
        setattr(exercise, field, value)
    
    db.commit()
    db.refresh(exercise)
    
    # Automated goal progress: recalc after commit (failure-isolated)
    trigger_goal_progress_recalc(db, current_user.id)
    
    return ResponseModel(
        success=True,
        data=exercise,
        message="Strength exercise updated successfully"
    )


@router.delete("/{workout_id}/strength-exercises/{exercise_id}", response_model=ResponseModel[None])
async def delete_strength_exercise(
    workout_id: int,
    exercise_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Delete a strength exercise from a workout
    """
    workout = db.query(Workout).filter(Workout.id == workout_id).first()
    
    if not workout:
        raise HTTPException(status_code=404, detail="Workout not found")
    
    # Tenant isolation check
    if workout.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    exercise = db.query(StrengthExercise).filter(StrengthExercise.id == exercise_id).first()
    
    if not exercise or exercise.workout_id != workout_id:
        raise HTTPException(status_code=404, detail="Strength exercise not found")
    
    db.delete(exercise)
    db.commit()
    
    # Automated goal progress: recalc after commit (failure-isolated)
    trigger_goal_progress_recalc(db, current_user.id)
    
    return ResponseModel(
        success=True,
        data=None,
        message="Strength exercise deleted successfully"
    )


@router.put("/{workout_id}/cardio-activities/{activity_id}", response_model=ResponseModel[CardioActivityResponse])
async def update_cardio_activity(
    workout_id: int,
    activity_id: int,
    activity_data: CardioActivityUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update a cardio activity belonging to a workout
    """
    workout = db.query(Workout).filter(Workout.id == workout_id).first()
    
    if not workout:
        raise HTTPException(status_code=404, detail="Workout not found")
    
    # Tenant isolation check
    if workout.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    activity = db.query(CardioActivity).filter(CardioActivity.id == activity_id).first()
    
    if not activity or activity.workout_id != workout_id:
        raise HTTPException(status_code=404, detail="Cardio activity not found")
    
    update_data = activity_data.dict(exclude_unset=True)
    for field, value in update_data.items():
        setattr(activity, field, value)
    
    db.commit()
    db.refresh(activity)
    
    # Automated goal progress: recalc after commit (failure-isolated)
    trigger_goal_progress_recalc(db, current_user.id)
    
    return ResponseModel(
        success=True,
        data=activity,
        message="Cardio activity updated successfully"
    )


@router.delete("/{workout_id}/cardio-activities/{activity_id}", response_model=ResponseModel[None])
async def delete_cardio_activity(
    workout_id: int,
    activity_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Delete a cardio activity from a workout
    """
    workout = db.query(Workout).filter(Workout.id == workout_id).first()
    
    if not workout:
        raise HTTPException(status_code=404, detail="Workout not found")
    
    # Tenant isolation check
    if workout.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    activity = db.query(CardioActivity).filter(CardioActivity.id == activity_id).first()
    
    if not activity or activity.workout_id != workout_id:
        raise HTTPException(status_code=404, detail="Cardio activity not found")
    
    db.delete(activity)
    db.commit()
    
    # Automated goal progress: recalc after commit (failure-isolated)
    trigger_goal_progress_recalc(db, current_user.id)
    
    return ResponseModel(
        success=True,
        data=None,
        message="Cardio activity deleted successfully"
    )
