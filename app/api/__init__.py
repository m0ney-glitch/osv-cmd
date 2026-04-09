from fastapi import APIRouter
from .auth import router as auth_router
from .dashboard import router as dash_router
from .clients import router as clients_router
from .talent import router as talent_router
from .tasks import router as tasks_router
from .tickets import router as tickets_router
from .sops import router as sops_router
from .finance import router as finance_router
from .leads import router as leads_router
from .ai import router as ai_router
from .org import router as org_router
from .portals import router as portals_router
from .system import router as system_router
from .messaging import router as messaging_router
from .extra import router as extra_router
from .telegram import router as telegram_router
from .social import router as social_router
from .automation import router as automation_router

router = APIRouter(prefix="/api")
router.include_router(auth_router)
router.include_router(dash_router)
router.include_router(clients_router)
router.include_router(talent_router)
router.include_router(tasks_router)
router.include_router(tickets_router)
router.include_router(sops_router)
router.include_router(finance_router)
router.include_router(leads_router)
router.include_router(ai_router)
router.include_router(org_router)
router.include_router(portals_router)
router.include_router(system_router)
router.include_router(messaging_router)
router.include_router(extra_router)
router.include_router(telegram_router)
router.include_router(social_router)
router.include_router(automation_router)
