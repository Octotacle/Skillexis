from database import SessionLocal, Vacancy, Skill, VacancySkill

def seed_skills():
    """Заполняет справочник навыков, если он пуст"""
    db = SessionLocal()
    
    if db.query(Skill).first():
        print("Справочник навыков уже заполнен.")
        db.close()
        return

    skills_data = [
        ("Python", "python, пайтон, питон"),
        ("Java", "java, джава"),
        ("C++", "c++, с++, cpp"),
        ("C#", "c#, с#, c sharp"),
        ("JavaScript", "javascript, js, джаваскрипт"),
        ("TypeScript", "typescript, ts"),
        ("PHP", "php, пхп"),
        ("SQL", "sql, скл, базы данных, субд"),
        ("PostgreSQL", "postgresql, postgres, постгрес"),
        ("MySQL", "mysql, мускул"),
        ("Oracle", "oracle, оракл"),
        ("1С", "1с, 1c, 1с:предприятие, 1с предприятие"),
        ("Git", "git, гит, github, gitlab"),
        ("Docker", "docker, докер, контейнеризация"),
        ("Linux", "linux, линукс, unix, ubuntu"),
        ("HTML", "html, хтмл"),
        ("CSS", "css, цсс"),
        ("React", "react, реакт"),
        ("Vue", "vue, вью"),
        ("Angular", "angular, ангуляр"),
        ("Django", "django, джанго"),
        ("FastAPI", "fastapi, фастапи"),
        ("Flask", "flask, фласк"),
        ("Spring", "spring, спринг"),
        ("REST API", "rest, rest api, restful, api"),
        ("JSON", "json, джейсон"),
        ("XML", "xml, хмл"),
        ("BPMN", "bpmn, idef0, epc"),
        ("SAP", "sap, сап"),
        ("Тестирование", "тестирование, автотесты, тесты, qa"),
        ("Web-верстка", "верстка, web-верстка, кроссбраузерная верстка"),
        ("Алгоритмы", "алгоритмы, структуры данных"),
    ]

    for name, aliases in skills_data:
        skill = Skill(name=name, aliases=aliases)
        db.add(skill)
    
    db.commit()
    db.close()
    print(f"Справочник заполнен: добавлено {len(skills_data)} навыков.")

def extract_skills_from_vacancies():
    """Ищет навыки в описаниях вакансий и связывает их"""
    db = SessionLocal()
    
    skills = db.query(Skill).all()
    vacancies = db.query(Vacancy).all()
    
    print(f"Начинаем анализ {len(vacancies)} вакансий...")
    total_links = 0

    for vac in vacancies:
        text_to_search = (vac.description or "").lower()
        
        for skill in skills:
            aliases = [a.strip().lower() for a in skill.aliases.split(",")]
            
            found = False
            for alias in aliases:
                if alias in text_to_search:
                    found = True
                    break
            
            if found:
                existing = db.query(VacancySkill).filter_by(vacancy_id=vac.id, skill_id=skill.id).first()
                if not existing:
                    link = VacancySkill(vacancy_id=vac.id, skill_id=skill.id)
                    db.add(link)
                    total_links += 1

    db.commit()
    db.close()
    print(f"Готово! Найдено и добавлено {total_links} связей между вакансиями и навыками.")

if __name__ == "__main__":
    seed_skills()
    extract_skills_from_vacancies()