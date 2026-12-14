import httpx
from database import SessionLocal, Vacancy
import asyncio
import json
import math

BASE_URL = "http://opendata.trudvsem.ru/api/v1/vacancies"

SEARCH_TEXTS = [
    "программист", "разработчик", "developer", "programmer",
    "инженер-программист", "software engineer", "frontend", 
    "backend", "fullstack", "тестировщик"
]
PAGE_SIZE = 100
REQUEST_DELAY = 1.0
MAX_RETRIES = 3
TIMEOUT = httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)

async def _get_json(params: dict):
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                resp = await client.get(BASE_URL, params=params)
                if resp.status_code == 200:
                    return resp.json()
        except Exception:
            pass
        await asyncio.sleep(attempt * 2)
    return None

async def get_total_count(text: str) -> int:
    data = await _get_json({"text": text, "limit": 1, "offset": 0})
    return int(data.get("meta", {}).get("total", 0)) if data else 0

async def fetch_page(text: str, offset: int) -> dict | None:
    return await _get_json({"text": text, "limit": PAGE_SIZE, "offset": offset})

def parse_education(edu_str) -> int:
    """Текст требования к образованию из API → код из EDU_LABELS.
    Порядок проверок важен: «Высшее образование — подготовка кадров высшей квалификации»
    содержит слово «высшее», но это аспирантура."""
    if not edu_str:
        return 0
    s = str(edu_str).lower()
    if "аспирант" in s or "высшей квалификации" in s: return 4
    if "магистр" in s or "специалитет" in s: return 3
    if "бакалавр" in s or "высшее" in s: return 2
    if "среднее профессиональное" in s or "среднее специальное" in s: return 1
    return 0  # «Общее образование», «Не указано», «Требования не предъявляются»


def _int_or_none(value):
    try:
        return int(float(value)) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def save_to_db(data: dict, seen: set | None = None) -> int:
    """Сохраняет новые вакансии со страницы ответа. В seen складываются id всех вакансий,
    которые пришли из API (и новых, и уже известных) — по ним потом удаляются устаревшие."""
    db = SessionLocal()
    saved = 0
    vacancies = ((data or {}).get("results") or {}).get("vacancies") or []
    try:
        for item in vacancies:
            vac = (item or {}).get("vacancy") or {}
            ext_id = vac.get("id")
            if not ext_id:
                continue
            if seen is not None:
                seen.add(ext_id)

            if db.query(Vacancy.id).filter(Vacancy.external_id == ext_id, Vacancy.source == "trudvsem").first():
                continue

            req = vac.get("requirement") if isinstance(vac.get("requirement"), dict) else {}
            db.add(Vacancy(
                source="trudvsem", external_id=ext_id,
                title=vac.get("job-name"),
                company=(vac.get("company") or {}).get("name"),
                region_name=(vac.get("region") or {}).get("name"),
                salary_from=_int_or_none(vac.get("salary_min")),
                salary_to=_int_or_none(vac.get("salary_max")),
                description=f"Требования: {vac.get('requirements', '')} Обязанности: {vac.get('duty', '')}".strip(),
                url=vac.get("vac_url"), raw_json=json.dumps(item, ensure_ascii=False),
                experience_years=_int_or_none(req.get("experience")) or 0,
                education=parse_education(req.get("education")),
            ))
            db.flush()  # чтобы повтор той же вакансии на странице нашёлся запросом выше
            saved += 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
    return saved

async def main(seen: set | None = None):
    grand_total = 0
    for text in SEARCH_TEXTS:
        print(f"\nИщем по запросу: «{text}»...")
        total = await get_total_count(text)
        if total == 0: continue
        pages = math.ceil(total / PAGE_SIZE)
        for page_idx in range(pages):
            data = await fetch_page(text, page_idx)
            if data:
                saved = save_to_db(data, seen)
                grand_total += saved
            await asyncio.sleep(REQUEST_DELAY)
    print(f"\nСбор завершён. Добавлено новых: {grand_total}")
    return grand_total

if __name__ == "__main__":
    asyncio.run(main())