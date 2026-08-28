from fastapi import APIRouter, HTTPException
from app.core.config import Config
from app.schemas.grouping import GroupRequest, GroupResponse
from app.services.grouper import PhraseGrouper
from fastapi.responses import StreamingResponse
from app.services.excel_report import build_grouping_workbook


router = APIRouter()
grouper = PhraseGrouper(Config())


@router.post("/group", response_model=GroupResponse, summary="Группировка фраз")
async def group_phrases(request: GroupRequest):
    try:
        return await grouper.group(request)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/health", summary="Проврека на работоспособность программы(живой ли сервис)")
async def health():
    return {"status": "ok"}


@router.get("/methods", summary='Способы группировки(смысловая, по общей теме, по намерению пользователя')
async def methods():
    return {
        "available": ["semantic", "topic", "intent"],
        "default": "semantic",
    }


@router.post("/group/excel", summary="Экспорт в виде excel")
async def group_to_excel(request: GroupRequest):
    result = await grouper.group(request)
    workbook = build_grouping_workbook(result)
    return StreamingResponse(
        workbook,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": 'attachment; filename="phrase_groups.xlsx"'
        },
    )