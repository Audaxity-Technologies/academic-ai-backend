"""What the signed-in user may use, and what every switch means.

One request serves both the navigation, which hides what is off, and the
institution settings page, which lists every switch with its description. The
settings page reads the catalogue from here rather than keeping its own list, so
the two cannot drift.
"""
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core import features
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db

router = APIRouter(prefix="/features", tags=["features"])


@router.get("")
def my_features(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return {"enabled": features.features_for_user(db, user),
            "catalogue": features.catalogue()}
