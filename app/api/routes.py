from fastapi import APIRouter, HTTPException, Request
from app.schemas.grouping import GroupRequest
from app.schemas.jobs import JobCreatedResponse, JobResponse
from fastapi.responses import StreamingResponse
from app.services.excel_report import build_grouping_workbook


router = APIRouter()


@router.get("/health", summary="Проверить работоспособность сервиса")
async def health():
    return {"status": "ok"}


@router.get("/methods", summary="Получить доступные способы группировки")
async def methods():
    return {
        "available": ["semantic", "topic"],
        "default": "semantic",
    }


@router.post("/jobs", response_model=JobCreatedResponse, status_code=202, summary="Создать задание на группировку фраз")
async def create_job(payload: GroupRequest, request: Request):
    store = request.app.state.job_store
    queue = request.app.state.job_queue
    job = store.create_job()
    await queue.enqueue(job.id, payload)
    return JobCreatedResponse(id=job.id, status=job.status)


@router.get("/jobs/{job_id}", response_model=JobResponse, summary="Получить статус и результат задания")
async def get_job(job_id: str, request: Request):
    store = request.app.state.job_store
    task = store.get_job(job_id)
    if task is None:
        raise HTTPException(status_code=404, detail='Задание не найдено')
    return task


@router.get("/jobs/{job_id}/excel", summary="Скачать результат задания в Excel")
async def get_job_excel(job_id: str, request: Request):
    store = request.app.state.job_store
    task = store.get_job(job_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Задание не найдено")
    if task.status != 'completed' or task.result is None:
        raise HTTPException(status_code=409, detail="Результат задания недоступен")
    workbook = build_grouping_workbook(task.result)
    return StreamingResponse(
        workbook,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": 'attachment; filename="phrase_groups.xlsx"'
        },
    )
