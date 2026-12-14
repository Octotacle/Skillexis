from fastapi import FastAPI, Request, Form, Query
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from starlette.middleware.sessions import SessionMiddleware
from database import SessionLocal, Vacancy, VacancySkill, Skill, User, UserSkill
from sqlalchemy import func
from sqlalchemy.orm import defer, load_only
from collections import Counter
from contextlib import asynccontextmanager, contextmanager
import hashlib, hmac, os, re, secrets
import math
import asyncio
import time
import parser as vac_parser
import extract_skills
import migrations

EDU_LABELS = {
    0: "Не указано",
    1: "Среднее профессиональное",
    2: "Бакалавриат",
    3: "Специалитет / магистратура",
    4: "Аспирантура",
}
SKILL_LEVELS = {1: "Слышал", 2: "Базовый", 3: "Уверенный", 4: "Продвинутый", 5: "Эксперт"}
MAX_EXPERIENCE = 50
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = "/data" if os.path.isdir("/data") else BASE_DIR
LAST_PARSE_FILE = os.path.join(DATA_DIR, "last_parse.txt")


@contextmanager
def db_session():
    """Сессия базы, которая закрывается всегда — даже если внутри случилась ошибка."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def load_secret_key() -> str:
    """Ключ подписи cookie-сессий. Берётся из переменной SECRET_KEY, а если её нет —
    из файла secret_key рядом с базой (создаётся один раз случайным).
    Раньше в таком случае использовался ключ из кода, и любой мог подделать сессию."""
    key = os.getenv("SECRET_KEY")
    if key:
        return key
    path = os.path.join(DATA_DIR, "secret_key")
    try:
        with open(path) as f:
            key = f.read().strip()
    except FileNotFoundError:
        key = ""
    if len(key) < 32:
        key = secrets.token_hex(32)
        with open(path, "w") as f:
            f.write(key)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    return key


async def update_database():
    """Обновление базы из API. Сейчас не запускается автоматически.
    Старые вакансии удаляются только ПОСЛЕ успешного сбора новых и только если API
    вернул достаточно данных — иначе сбой API оставил бы сайт пустым."""
    seen = set()
    print("Запускаем парсер...")
    await vac_parser.main(seen)

    with db_session() as db:
        known = db.query(Vacancy.id, Vacancy.external_id).filter(Vacancy.source == "trudvsem").all()
        if not seen or len(seen) < 0.5 * len(known):
            print(f"API вернул слишком мало вакансий ({len(seen)} из {len(known)}) — старые не удаляем.")
        else:
            stale = [vid for vid, ext in known if ext not in seen]
            for i in range(0, len(stale), 500):
                chunk = stale[i:i + 500]
                db.query(VacancySkill).filter(VacancySkill.vacancy_id.in_(chunk)).delete(synchronize_session=False)
                db.query(Vacancy).filter(Vacancy.id.in_(chunk)).delete(synchronize_session=False)
            db.commit()
            print(f"Удалено устаревших вакансий: {len(stale)}")

    print("Извлекаем навыки...")
    await asyncio.to_thread(extract_skills.main)
    with open(LAST_PARSE_FILE, "w") as f:
        f.write(str(time.time()))
    print("База данных успешно обновлена!")


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        migrations.run()
    except Exception as e:  # сайт должен подняться, даже если миграция не удалась
        print(f"⚠️ Миграция данных не выполнена: {e}")
    print("✅ Сервер запущен. Автообновление отключено. Используется загруженная база.")
    yield


app = FastAPI(title="Skillexis", lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=load_secret_key(),
    https_only=bool(os.getenv("FLY_APP_NAME")),  # на Fly cookie только по HTTPS
    same_site="lax",
)
app.mount("/static", StaticFiles(directory=os.path.join(BASE_DIR, "static")), name="static")

templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "templates"))


def hash_password(p: str) -> str:
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha256", p.encode(), salt, 100_000)
    return salt.hex() + ":" + key.hex()


def verify_password(p: str, h: str) -> bool:
    try:
        s, k = h.split(":")
        digest = hashlib.pbkdf2_hmac("sha256", p.encode(), bytes.fromhex(s), 100_000).hex()
        return hmac.compare_digest(digest, k)  # сравнение за постоянное время
    except Exception:
        return False


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def find_user_by_email(db, email: str):
    """Поиск без учёта регистра: старые аккаунты могли быть сохранены с заглавными буквами."""
    return (db.query(User).filter(func.lower(User.email) == normalize_email(email))
              .order_by(User.id).first())


class ScoringData:
    """Всё, что нужно для подсчёта совпадений, загруженное из базы за 3 запроса.

    Раньше на каждую вакансию делалось несколько запросов к базе (а внутри — ещё
    по запросу на каждый навык), т.е. десятки тысяч запросов на одну страницу.
    На слабой машине Fly.io это выливалось в таймауты и «падение» сайта.
    """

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
    with db_session() as db:
        return db.query(User).filter(User.id == uid).first()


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
            result.append({"id": skill_id, "name": name, "count": cnt})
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
    with db_session() as db:
        regions = [r[0] for r in db.query(Vacancy.region_name)
                   .filter(Vacancy.region_name.isnot(None)).distinct().order_by(Vacancy.region_name)]
    return templates.TemplateResponse(request=request, name="index.html", context={
        "user": user,
        "edu_labels": EDU_LABELS,
        "regions": regions,
    })


@app.get("/api/vacancies")
def api_vacancies(
    request: Request,
    min_score: float = Query(15, ge=0, le=100),
    show_insufficient_exp: str = "",
    show_insufficient_edu: str = "",
    salary_min: int = Query(0, ge=0),
    salary_max: int = Query(0, ge=0),
    search: str = Query("", max_length=200),
    region: str = Query("", max_length=200),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
):
    user = get_current_user(request)
    if not user:
        return JSONResponse({"error": "unauthorized"}, status_code=401)

    show_exp_flag = show_insufficient_exp == "on"
    show_edu_flag = show_insufficient_edu == "on"
    search_lower = search.strip().lower()

    results = []
    with db_session() as db:
        data = ScoringData(user.id, db)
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

            if search_lower and not (search_lower in (vac.title or "").lower()
                                     or search_lower in (vac.company or "").lower()):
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

    results.sort(key=lambda x: x["score"], reverse=True)
    total = len(results)
    start = (page - 1) * limit

    return {
        "vacancies": results[start:start + limit],
        "edu_labels": EDU_LABELS,
        "total": total,
        "page": page,
        "pages": math.ceil(total / limit),
    }


def _register_page(request, error=None, form=None):
    return templates.TemplateResponse(request=request, name="register.html", context={
        "error": error, "user": None, "edu_labels": EDU_LABELS,
        "form": form or {"name": "", "email": "", "experience_years": 0, "education": 1},
    })


@app.get("/register", response_class=HTMLResponse)
def register_form(request: Request):
    if get_current_user(request):
        return RedirectResponse("/profile", status_code=303)
    return _register_page(request)


@app.post("/register", response_class=HTMLResponse)
def register(request: Request,
             name: str = Form(...), email: str = Form(...),
             password: str = Form(...),
             experience_years: int = Form(0), education: int = Form(1)):
    name = name.strip()
    email = normalize_email(email)
    form = {"name": name, "email": email, "experience_years": experience_years, "education": education}

    if not (1 <= len(name) <= 100):
        return _register_page(request, "Укажи имя (до 100 символов)", form)
    if len(email) > 254 or not EMAIL_RE.match(email):
        return _register_page(request, "Похоже, email указан с ошибкой", form)
    if not (6 <= len(password) <= 128):
        return _register_page(request, "Пароль должен быть от 6 до 128 символов", form)
    if not (0 <= experience_years <= MAX_EXPERIENCE):
        return _register_page(request, f"Опыт — от 0 до {MAX_EXPERIENCE} лет", form)
    if education not in EDU_LABELS:
        return _register_page(request, "Выбери образование из списка", form)

    with db_session() as db:
        if find_user_by_email(db, email):
            return _register_page(request, "Email уже зарегистрирован", form)
        u = User(email=email, name=name, password_hash=hash_password(password),
                 experience_years=experience_years, education=education)
        db.add(u); db.commit(); db.refresh(u)
        request.session["user_id"] = u.id
    return RedirectResponse("/profile", status_code=303)


@app.get("/login", response_class=HTMLResponse)
def login_form(request: Request):
    if get_current_user(request):
        return RedirectResponse("/profile", status_code=303)
    return templates.TemplateResponse(request=request, name="login.html",
                                      context={"error": None, "user": None, "email": ""})


@app.post("/login", response_class=HTMLResponse)
def login(request: Request, email: str = Form(...), password: str = Form(...)):
    with db_session() as db:
        u = find_user_by_email(db, email)
    if not u or not verify_password(password, u.password_hash):
        return templates.TemplateResponse(request=request, name="login.html",
            context={"error": "Неверный email или пароль", "user": None, "email": normalize_email(email)})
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

    with db_session() as db:
        all_skills = db.query(Skill).order_by(Skill.name).all()
        my_skills = [{"id": us_id, "skill_id": s_id, "name": s_name, "level": lvl}
                     for us_id, s_id, s_name, lvl in
                     db.query(UserSkill.id, UserSkill.skill_id, Skill.name, UserSkill.level)
                       .join(Skill, Skill.id == UserSkill.skill_id)
                       .filter(UserSkill.user_id == user.id)]
        avg_level = round(sum(s["level"] for s in my_skills) / len(my_skills), 1) if my_skills else 0
        recommendations = get_recommendations(user.id, db)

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
    with db_session() as db:
        u = db.query(User).filter(User.id == user.id).first()
        if u:
            u.experience_years = min(max(experience_years, 0), MAX_EXPERIENCE)
            if education in EDU_LABELS:
                u.education = education
            db.commit()
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/skills/add")
def add_skill(request: Request, skill_id: int = Form(...), level: int = Form(3)):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", status_code=303)
    if level not in SKILL_LEVELS:
        return RedirectResponse("/profile", status_code=303)
    with db_session() as db:
        if not db.query(Skill.id).filter(Skill.id == skill_id).first():
            return RedirectResponse("/profile", status_code=303)
        ex = db.query(UserSkill).filter_by(user_id=user.id, skill_id=skill_id).first()
        if ex: ex.level = level
        else: db.add(UserSkill(user_id=user.id, skill_id=skill_id, level=level))
        db.commit()
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/skills/update")
def update_skill(request: Request, user_skill_id: int = Form(...), level: int = Form(3)):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", status_code=303)
    if level in SKILL_LEVELS:
        with db_session() as db:
            us = db.query(UserSkill).filter_by(id=user_skill_id, user_id=user.id).first()
            if us:
                us.level = level
                db.commit()
    return RedirectResponse("/profile", status_code=303)


@app.post("/profile/skills/delete")
def delete_skill(request: Request, user_skill_id: int = Form(...)):
    user = get_current_user(request)
    if not user: return RedirectResponse("/login", status_code=303)
    with db_session() as db:
        us = db.query(UserSkill).filter_by(id=user_skill_id, user_id=user.id).first()
        if us:
            db.delete(us)
            db.commit()
    return RedirectResponse("/profile", status_code=303)


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8080))
    uvicorn.run(app, host="0.0.0.0", port=port)
