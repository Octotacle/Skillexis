"""Миграции данных. Запускаются при старте сервера, каждая — один раз на базу.
Отметка о выполнении хранится в самой базе (таблица app_meta), поэтому если на сервер
загрузят другую базу, её тоже исправят."""
import json
from database import SessionLocal, AppMeta, Vacancy
from parser import parse_education
import extract_skills

DATA_VERSION = 2


def _fix_education(db):
    """Пересчитать образование по исходным данным API (раньше «Высшее образование»
    и аспирантура сохранялись как «Не указано»)."""
    changed = 0
    for vac in db.query(Vacancy).filter(Vacancy.raw_json.isnot(None)):
        try:
            req = (json.loads(vac.raw_json).get("vacancy") or {}).get("requirement") or {}
            edu = parse_education(req.get("education") if isinstance(req, dict) else None)
        except (ValueError, AttributeError):
            continue
        if vac.education != edu:
            vac.education = edu
            changed += 1
    db.commit()
    return changed


def run():
    db = SessionLocal()
    try:
        meta = db.get(AppMeta, "data_version")
        current = int(meta.value) if meta else 1
        if current >= DATA_VERSION:
            return
        print(f"Миграция данных {current} → {DATA_VERSION}...")
        print(f"  образование исправлено у {_fix_education(db)} вакансий")
        links = extract_skills.extract_skills_from_vacancies(db)
        print(f"  связи с навыками пересобраны: {links}")
        if meta:
            meta.value = str(DATA_VERSION)
        else:
            db.add(AppMeta(key="data_version", value=str(DATA_VERSION)))
        db.commit()
        print("Миграция завершена.")
    finally:
        db.close()


if __name__ == "__main__":
    run()
