import re
from database import SessionLocal, Vacancy, Skill, VacancySkill

# Синонимы, которые дают ложные срабатывания даже как отдельные слова.
# «го» — разговорное слово, к языку Go отношения не имеет.
BAD_ALIASES = {"Go": {"го"}}

_CYR = "а-яё"
# Окончания, которые отрезаются от русских синонимов перед поиском (длинные — первыми)
_ENDINGS = ("ами", "ями", "ого", "его", "ому", "ему", "ыми", "ими",
            "ий", "ый", "ой", "ая", "яя", "ое", "ее", "ые", "ие", "ов", "ев",
            "а", "я", "о", "е", "ы", "и", "ь", "й", "у", "ю")


def _word_pattern(word: str) -> str:
    """Регулярка для одного слова синонима.
    Английские слова и короткие русские ищутся целиком (после них допустимы цифры: html5, python3).
    Длинные русские слова — по основе с окончанием до 3 букв, чтобы находились падежи:
    «архитектура» → архитектуры, архитектурой; но «тесты» не совпадёт с «тестовое»."""
    if re.fullmatch(f"[{_CYR}]+", word) and len(word) >= 5:
        stem = word
        for end in _ENDINGS:
            if word.endswith(end) and len(word) - len(end) >= 4:
                stem = word[: -len(end)]
                break
        return re.escape(stem) + f"[{_CYR}]{{0,3}}"
    return re.escape(word)


def alias_regex(aliases):
    parts = []
    for alias in sorted(aliases, key=len, reverse=True):
        words = alias.split()
        parts.append(r"\s+".join(_word_pattern(w) for w in words))
    # слева — не буква/цифра/«+»/«#», справа — не буква/«+»/«#» (цифры можно: css3, vue3)
    return re.compile(r"(?<![\w+#])(?:" + "|".join(parts) + r")(?![^\W\d]|[+#])", re.IGNORECASE)


def skill_aliases(skill):
    bad = BAD_ALIASES.get(skill.name, set())
    return [a.strip().lower() for a in (skill.aliases or "").split(",") if a.strip() and a.strip().lower() not in bad]


def find_skills(text, compiled):
    """compiled: список (skill_id, regex). Возвращает id навыков, найденных в тексте."""
    return [sid for sid, rx in compiled if rx.search(text)]


def seed_skills():
    db = SessionLocal()
    if db.query(Skill).first():
        print("Справочник навыков уже заполнен.")
        db.close()
        return

    skills_data = [
        ("Python", "python, пайтон, питон"), ("Java", "java, джава"),
        ("C++", "c++, с++, cpp"), ("C#", "c#, с#, c sharp"),
        ("JavaScript", "javascript, js, джаваскрипт"), ("TypeScript", "typescript, ts"),
        ("PHP", "php, пхп"), ("SQL", "sql, скл, базы данных, субд"),
        ("PostgreSQL", "postgresql, postgres, постгрес"), ("MySQL", "mysql, мускул"),
        ("Oracle", "oracle, оракл"), ("1С", "1с, 1c, 1с:предприятие, 1с предприятие"),
        ("Git", "git, гит, github, gitlab"), ("Docker", "docker, докер, контейнеризация"),
        ("Linux", "linux, линукс, unix, ubuntu"), ("HTML", "html, хтмл"),
        ("CSS", "css, цсс"), ("React", "react, реакт"),
        ("Vue", "vue, вью"), ("Angular", "angular, ангуляр"),
        ("Django", "django, джанго"), ("FastAPI", "fastapi, фастапи"),
        ("Flask", "flask, фласк"), ("Spring", "spring, спринг"),
        ("REST API", "rest, rest api, restful, api"), ("JSON", "json, джейсон"),
        ("XML", "xml, хмл"), ("BPMN", "bpmn, idef0, epc"),
        ("SAP", "sap, сап"), ("Тестирование", "тестирование, автотесты, тесты, qa"),
        ("Web-верстка", "верстка, web-верстка, кроссбраузерная верстка"), ("Алгоритмы", "алгоритмы, структуры данных"),
    ]

    for name, aliases in skills_data:
        db.add(Skill(name=name, aliases=aliases))

    db.commit()
    db.close()
    print(f"Справочник заполнен: добавлено {len(skills_data)} навыков.")


def extract_skills_from_vacancies(db=None):
    """Полностью пересобирает связи «вакансия — навык».
    Старые связи удаляются, иначе ложные совпадения прошлых запусков остались бы навсегда.
    Ищем в названии и в описании вакансии."""
    own = db is None
    db = db or SessionLocal()
    try:
        compiled = [(s.id, alias_regex(skill_aliases(s))) for s in db.query(Skill).all() if skill_aliases(s)]
        vacancies = db.query(Vacancy.id, Vacancy.title, Vacancy.description).all()
        print(f"Начинаем анализ {len(vacancies)} вакансий...")

        db.query(VacancySkill).delete(synchronize_session=False)
        links = []
        for vac_id, title, description in vacancies:
            text = f"{title or ''}\n{description or ''}".lower()
            for sid in find_skills(text, compiled):
                links.append({"vacancy_id": vac_id, "skill_id": sid})
        if links:
            db.bulk_insert_mappings(VacancySkill, links)
        db.commit()
        print(f"Готово! Найдено {len(links)} связей между вакансиями и навыками.")
        return len(links)
    except Exception:
        db.rollback()
        raise
    finally:
        if own:
            db.close()


def main():
    seed_skills()
    extract_skills_from_vacancies()


if __name__ == "__main__":
    main()
