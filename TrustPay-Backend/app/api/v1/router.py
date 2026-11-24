from fastapi import APIRouter

from app.api.v1 import contacts, demo, wallet

router = APIRouter(prefix="/api/v1")
router.include_router(demo.router)
router.include_router(wallet.router)
router.include_router(contacts.router)
