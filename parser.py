import httpx
from database import SessionLocal, Vacancy
import asyncio
import json
import math

BASE_URL = "http://opendata.trudvsem.ru/api/v1/vacancies"
# Список ключевых слов для поиска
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


def save_to_db(data: dict) -> int:
    db = SessionLocal()
    saved = 0
    vacancies = data.get("results", {}).get("vacancies", []) or []
    
    for item in vacancies:
        vac = item.get("vacancy", {})
        ext_id = vac.get("id")
        if not ext_id: continue

        if db.query(Vacancy).filter(Vacancy.external_id == ext_id, Vacancy.source == "trudvsem").first():
            continue

        try: salary_from = int(vac.get("salary_min")) if vac.get("salary_min") else None
        except: salary_from = None
        try: salary_to = int(vac.get("salary_max")) if vac.get("salary_max") else None
        except: salary_to = None

        req = vac.get("requirement", {})
        experience_years = int(req.get("experience", 0) or 0) if isinstance(req, dict) else 0
        edu_str = req.get("education") if isinstance(req, dict) else None
        
        edu_val = 0
        if edu_str:
            s = edu_str.lower()
            if "бакалавр" in s: edu_val = 2
            elif "магистр" in s or "специалитет" in s: edu_val = 3
            elif "аспирант" in s: edu_val = 4
            elif "среднее" in s: edu_val = 1

        new_vac = Vacancy(
            source="trudvsem", external_id=ext_id,
            title=vac.get("job-name"), company=vac.get("company", {}).get("name"),
            salary_from=salary_from, salary_to=salary_to,
            description=f"Требования: {vac.get('requirements', '')} Обязанности: {vac.get('duty', '')}".strip(),
            url=vac.get("vac_url"), raw_json=json.dumps(item, ensure_ascii=False),
            experience_years=experience_years, education=edu_val
        )
        db.add(new_vac)
        saved += 1
    db.commit(); db.close()
    return saved


async def main():
    grand_total = 0
    for text in SEARCH_TEXTS:
        print(f"\n🔍 Ищем по запросу: «{text}»...")
        total = await get_total_count(text)
        if total == 0: continue

        pages = math.ceil(total / PAGE_SIZE)
        print(f"📊 Найдено: {total} → {pages} стр.")

        for page_idx in range(pages):
            data = await fetch_page(text, page_idx)
            if data:
                saved = save_to_db(data)
                grand_total += saved
                print(f"  📄 Стр {page_idx + 1}/{pages}: +{saved} (всего {grand_total})")
            await asyncio.sleep(REQUEST_DELAY)

    print(f"\n🎉 Сбор завершён. Добавлено новых: {grand_total}")

if __name__ == "__main__":
    asyncio.run(main())