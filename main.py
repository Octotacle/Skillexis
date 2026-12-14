from fastapi import FastAPI, Request, Form
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from starlette.middleware.sessions import SessionMiddleware
from database import SessionLocal, Vacancy, VacancySkill, Skill, User, UserSkill
from sqlalchemy.orm import defer, load_only
from collections import Counter
import hashlib, os
import math
import asyncio
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from contextlib import asynccontextmanager
import time
import parser as vac_parser
import extract_skills

EDU_LABELS = {
    0: "Не указано",
    1: "Среднее профессиональное",
    2: "Бакалавриат",
    3: "Специалитет / магистратура",
    4: "Аспирантура",
}

DATA_DIR = "/data" if os.path.exists("/data") else "."
LAST_PARSE_FILE = os.path.join(DATA_DIR, "last_parse.txt")

async def update_database():
    print("Начинаем очистку старых вакансий...")
    db = SessionLocal()
    try:
        db.query(VacancySkill).delete(synchronize_session=False)
        db.query(Vacancy).delete(synchronize_session=False)
        db.commit()
    except Exception as e:
        print(f"Ошибка при очистке: {e}")
        db.rollback()
    finally:
        db.close()

    print("Запускаем парсер...")
    await vac_parser.main()
    
    print("Извлекаем навыки из новых вакансий...")
    await asyncio.to_thread(extract_skills.main)
    
    with open(LAST_PARSE_FILE, "w") as f:
        f.write(str(time.time()))
    
    print("База данных успешно обновлена!")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Автообновление отключено. Сервер использует базу данных, загруженную вручную.
    print("✅ Сервер запущен. Автообновление отключено. Используется загруженная база.")
    yield
    # При выключении ничего останавливать не нужно

app = FastAPI(title="Skillexis", lifespan=lifespan)
app.add_middleware(SessionMiddleware, secret_key=os.getenv("SECRET_KEY", "local-dev-key-123"))
app.mount("/static", StaticFiles(directory="static"), name="static")

templates = Jinja2Templates(directory="templates")

def hash_password(p: str) -> str:
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha256", p.encode(), salt, 100_000)
    return salt.hex() + ":" + key.hex()

def verify_password(p: str, h: str) -> bool:
    try:
        s, k = h.split(":")
        return hashlib.pbkdf2_hmac("sha256", p.encode(), bytes.fromhex(s), 100_000).hex() == k
    except Exception:
        return False

class ScoringData:
    def __init__(self, user_id, db):
        self.skill_names = {s_id: name for s_id, name in db.query(Skill.id, Skill.name)}
        self.user_skills = {s_id: lvl for s_id, lvl in
                            db.query(UserSkill.skill_id, UserSkill.level)
                              .filter(UserSkill.user_id == user_id)}
        self.vac_skills = {}
        for vac_id, s_id, min_level in (db.query(VacancySkill.vacancy_id,
                                                  VacancySkill.skill_id,
                                                  VacancySkill.min_level)
                                          .order_by(VacancySkill.id)):
            self.vac_skills.setdefault(vac_id, []).append((s_id, min_level))

    def score(self, user, vac):
        vac_skills = self.vac_skills.get(vac.id)
        if not vac_skills:
            return None, []

        total_required = 0
        matched = 0
        missing = []
        for skill_id, min_level in vac_skills:
            name = self.skill_names.get(skill_id)
            if name is None: continue
            m = min_level or 3
            total_required += m
            ul = self.user_skills.get(skill_id, 0)
            matched += min(ul, m)
            if ul == 0:
                missing.append(name)
            elif ul < m:
                missing.append(f"{name} (нужно {m}, у вас {ul})")

        if total_required == 0:
            return None, []

        base = matched / total_required * 100
        vac_exp = vac.experience_years or 0
        user_exp = user.experience_years or 0
        exp_penalty = min(1.0, (user_exp + 1) / (vac_exp + 1))
        return round(base * exp_penalty, 1), missing


def calculate_match_score(user_id, vacancy_id, db):
    user = db.query(User).filter(User.id == user_id).first()
    vac = db.query(Vacancy).filter(Vacancy.id == vacancy_id).first()
    if not user or not vac:
        return None, []
    return ScoringData(user_id, db).score(user, vac)

def get_current_user(request: Request):
    uid = request.session.get("user_id")
    if not uid: return None
    db = SessionLocal()
    u = db.query(User).filter(User.id == uid).first()
    db.close()
    return u

def get_recommendations(user_id, db):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        return []
    data = ScoringData(user_id, db)
    counter = Counter()
    # Для подсчёта нужны только id и опыт — тяжёлые описания не грузим.
    for vac in db.query(Vacancy).options(load_only(Vacancy.id, Vacancy.experience_years)):
        score, _ = data.score(user, vac)
        if score and score >= 30:
            for skill_id, _lvl in data.vac_skills.get(vac.id, []):
                if skill_id not in data.user_skills:
                    counter[skill_id] += 1
    result = []
    for skill_id, cnt in counter.most_common(5):
        name = data.skill_names.get(skill_id)
        if name:
            result.append({"name": name, "count": cnt})
    return result

@app.get("/", response_class=HTMLResponse)
def landing(request: Request):
    user = get_current_user(request)
    return templates.TemplateResponse(request=request, name="landing.html",
                                       context={"user": user})

@app.get("/vacancies", response_class=HTMLResponse)
def vacancies_page(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=303)
        
    db = SessionLocal()
    regions = [r[0] for r in db.query(Vacancy.region_name).filter(Vacancy.region_name != None).distinct().order_by(Vacancy.region_name).all()]
    db.close()
    
    return templates.TemplateResponse(request=request, name="index.html", context={
        "user": user,
        "edu_labels": EDU_LABELS,
        "regions": regions,
    })

@app.get("/api/vacancies")
def api_vacancies(
    request: Request,
    min_score: float = 15,
    show_insufficient_exp: str = "",
    show_insufficient_edu: str = "",
    salary_min: int = 0,
    salary_max: int = 0,
    search: str = "",
    region: str = "",
    page: int = 1,
    limit: int = 20,
):
    user = get_current_user(request)
    if not user:
        return JSONResponse({"error": "unauthorized"}, status_code=401)

    db = SessionLocal()
    show_exp_flag = show_insufficient_exp == "on"
    show_edu_flag = show_insufficient_edu == "on"

    data = ScoringData(user.id, db)
    results = []
    for vac in db.query(Vacancy).options(defer(Vacancy.raw_json)):
        if vac.id not in data.vac_skills:
            continue
        if not show_edu_flag and (user.education or 0) < (vac.education or 0):
            continue
        if not show_exp_flag and (user.experience_years or 0) < (vac.experience_years or 0):
            continue

        v_salary = vac.salary_from or vac.salary_to or 0
        if salary_min > 0 and v_salary < salary_min:
            continue
        if salary_max > 0 and v_salary > salary_max:
            continue

        if search:
            search_lower = search.lower()
            title_match = search_lower in (vac.title or "").lower()
            company_match = search_lower in (vac.company or "").lower()
            if not (title_match or company_match):
                continue
        
        if region and vac.region_name != region:
            continue

        score, missing = data.score(user, vac)
        if score is None or score < min_score:
            continue

        results.append({
            "title": vac.title, 
            "company": vac.company,
            "region_name": vac.region_name or "Не указан",
            "salary_from": vac.salary_from, 
            "salary_to": vac.salary_to,
            "url": vac.url, 
            "score": score, 
            "missing": missing,
            "experience_years": vac.experience_years or 0,
            "education": vac.education or 0,
            "user_exp": user.experience_years or 0,
            "user_edu": user.education or 0,
            "description": vac.description
        })

    db.close()
    results.sort(key=lambda x: x["score"], reverse=True)
    
    total = len(results)
    start = (page - 1) * limit
    end = start + limit
    paginated_results = results[start:end]

    return {
        "vacancies": paginated_results, 
        "edu_labels": EDU_LABELS,
        "total": total,
        "page": page,
        "pages": math.ceil(total / limit)
    }

@app.get("/register", response_class=HTMLResponse)
def register_form(request: Request):
    user = get_current_user(request)
    if user: return RedirectResponse("/profile", status_code=303)
    return templates.TemplateResponse(request=request, name="register.html",
                                       context={"error": None, "user": None,
                                                "edu_labels": EDU_LABELS})

@app.post("/register", response_class=HTMLResponse)
def register(request: Request,
             name: str = Form(...), email: str = Form(...),
             password: str = Form(...),
             experience_years: int = Form(0), education: int = Form(1)):
    db = SessionLocal()
    if db.query(User).filter(User.email == email).first():
        db.close()
        return templates.TemplateResponse(request=request, name="register.html",
            context={"error": "Email уже зарегистрирован", "user": None,
                     "edu_labels": EDU_LABELS})
    u = User(email=email, name=name,
             password_hash=hash_password(password),
             experience_years=experience_years, education=education)
    db.add(u); db.commit(); db.refresh(u)
    request.session["user_id"] = u.id
    db.close()
    return RedirectResponse("/profile", status_code=303)

@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    user = get_current_user(request)
    if user: return RedirectResponse("/profile", status_code=303)
    return templates.TemplateResponse(request=request, name="login.html",
                                       context={"error": None, "user": None})

@app.post("/login", response_class=HTMLResponse)
def login(request: Request, email: str = Form(...), password: str = Form(...)):
    db = SessionLocal()
    u = db.query(User).filter(User.email == email).first()
    db.close()
    if not u or not verify_password(password, u.password_hash):
        return templates.TemplateResponse(request=request, name="login.html",
            context={"error": "Неверный email или пароль", "user": None})
    request.session["user_id"] = u.id
    return RedirectResponse("/profile", status_code=303)

@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)

@app.get("/profile", response_class=HTMLResponse)
def profile(request: Request):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", status_code=303)

    db = SessionLocal()
    all_skills = db.query(Skill).order_by(Skill.name).all()
    my_skills = []
    for us in db.query(UserSkill).filter(UserSkill.user_id == user.id).all():
        skill = db.query(Skill).filter(Skill.id == us.skill_id).first()
        if skill:
            my_skills.append({"id": us.id, "skill_id": us.skill_id,
                              "name": skill.name, "level": us.level})

    avg_level = round(sum(s["level"] for s in my_skills) / len(my_skills), 1) if my_skills else 0
    recommendations = get_recommendations(user.id, db)
    db.close()

    return templates.TemplateResponse(request=request, name="profile.html", context={
        "user": user, "all_skills": all_skills, "my_skills": my_skills,
        "avg_level": avg_level, "recommendations": recommendations,
        "edu_labels": EDU_LABELS,
    })

@app.post("/profile/settings")
def update_settings(request: Request,
                    experience_years: int = Form(0),
                    education: int = Form(1)):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", status_code=303)
    db = SessionLocal()
    u = db.query(User).filter(User.id == user.id).first()
    if u:
        u.experience_years = experience_years
        u.education = education
        db.commit()
    db.close()
    return RedirectResponse("/profile", status_code=303)

@app.post("/profile/skills/add")
def add_skill(request: Request, skill_id: int = Form(...), level: int = Form(3)):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", status_code=303)
    db = SessionLocal()
    ex = db.query(UserSkill).filter_by(user_id=user.id, skill_id=skill_id).first()
    if ex: ex.level = level
    else: db.add(UserSkill(user_id=user.id, skill_id=skill_id, level=level))
    db.commit(); db.close()
    return RedirectResponse("/profile", status_code=303)

@app.post("/profile/skills/update")
def update_skill(request: Request, user_skill_id: int = Form(...), level: int = Form(3)):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", status_code=303)
    db = SessionLocal()
    us = db.query(UserSkill).filter_by(id=user_skill_id, user_id=user.id).first()
    if us: us.level = level; db.commit()
    db.close()
    return RedirectResponse("/profile", status_code=303)

@app.post("/profile/skills/delete")
def delete_skill(request: Request, user_skill_id: int = Form(...)):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", status_code=303)
    db = SessionLocal()
    us = db.query(UserSkill).filter_by(id=user_skill_id, user_id=user.id).first()
    if us: db.delete(us); db.commit()
    db.close()
    return RedirectResponse("/profile", status_code=303)

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8080))
    uvicorn.run(app, host="0.0.0.0", port=port)