from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from datetime import datetime, timezone, timedelta
from app.database import get_db
from app.middleware.auth import get_current_user, get_current_admin
from app.models.user import User
from app.schemas.user import UserOut, UserUpdate, ChangePassword
from app.services.security import hash_password, verify_password

router = APIRouter(prefix="/api/user", tags=["user"])


@router.get("/me", response_model=UserOut)
async def get_me(user: User = Depends(get_current_user)):
    return user


@router.get("/admin/stats")
async def admin_stats(
    admin: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
):
    total_users = (await db.execute(select(func.count(User.id)))).scalar() or 0
    logged_in = (
        await db.execute(select(func.count(User.id)).where(User.login_count > 0))
    ).scalar() or 0
    never_logged = total_users - logged_in

    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    logins_today = (
        await db.execute(
            select(func.count(User.id)).where(User.last_login >= today_start)
        )
    ).scalar() or 0

    # últimos 10 usuários que logaram
    recent = (
        await db.execute(
            select(User.email, User.name, User.last_login, User.login_count, User.created_at)
            .where(User.last_login.is_not(None))
            .order_by(User.last_login.desc())
            .limit(10)
        )
    ).all()

    return {
        "total_users": total_users,
        "users_who_logged_in": logged_in,
        "users_never_logged_in": never_logged,
        "logins_today": logins_today,
        "recent_logins": [
            {
                "email": r[0],
                "name": r[1],
                "last_login": r[2].isoformat() if r[2] else None,
                "login_count": r[3] or 0,
                "created_at": r[4].isoformat() if r[4] else None,
            }
            for r in recent
        ],
    }


@router.put("/me", response_model=UserOut)
async def update_me(data: UserUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if data.name is not None:
        user.name = data.name.strip()
    if data.email is not None and data.email != user.email:
        result = await db.execute(select(User).where(User.email == data.email.lower()))
        if result.scalar_one_or_none():
            raise HTTPException(status_code=409, detail="Email já cadastrado")
        user.email = data.email.lower()
    await db.commit()
    await db.refresh(user)
    return user


@router.post("/change-password")
async def change_password(data: ChangePassword, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if not verify_password(data.current_password, user.password_hash):
        raise HTTPException(status_code=400, detail="Senha atual incorreta")
    user.password_hash = hash_password(data.new_password)
    await db.commit()
    return {"message": "Senha alterada com sucesso."}