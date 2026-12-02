from fastapi import APIRouter

from app.api.v1 import (
    auth,
    autopay,
    contacts,
    conversations,
    demo,
    drafts,
    security,
    transactions,
    voice,
    wallet,
)

router = APIRouter(prefix="/api/v1")
router.include_router(auth.router)
router.include_router(demo.router)
router.include_router(wallet.router)
router.include_router(contacts.router)
router.include_router(conversations.router)
router.include_router(voice.router)
router.include_router(drafts.router)
router.include_router(transactions.router)
router.include_router(security.router)
router.include_router(autopay.router)
