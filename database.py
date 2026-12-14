import os
from sqlalchemy import create_engine, Column, Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.orm import declarative_base, sessionmaker
import datetime

# На Fly.io база лежит на томе /data, локально — рядом с кодом.
# Можно переопределить переменной окружения DATABASE_PATH.
_HERE = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_DB = "/data/job_platform.db" if os.path.isdir("/data") else os.path.join(_HERE, "job_platform.db")
DATABASE_PATH = os.environ.get("DATABASE_PATH", _DEFAULT_DB)
DATABASE_URL = f"sqlite:///{DATABASE_PATH}"

engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True, index=True)
    email = Column(String, unique=True, index=True)
    name = Column(String)
    password_hash = Column(String)
    experience_years = Column(Integer, default=0)
    education = Column(Integer, default=1)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

class Skill(Base):
    __tablename__ = "skills"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, index=True)
    aliases = Column(String)

class UserSkill(Base):
    __tablename__ = "user_skills"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), index=True)
    skill_id = Column(Integer, ForeignKey("skills.id"), index=True)
    level = Column(Integer, default=1)

class Vacancy(Base):
    __tablename__ = "vacancies"
    id = Column(Integer, primary_key=True, index=True)
    source = Column(String, index=True)
    external_id = Column(String, index=True)
    title = Column(String)
    company = Column(String)
    region_name = Column(String, index=True, nullable=True)
    salary_from = Column(Integer, nullable=True)
    salary_to = Column(Integer, nullable=True)
    description = Column(Text)
    url = Column(String)
    raw_json = Column(Text, nullable=True)
    experience_years = Column(Integer, default=0)
    education = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.datetime.utcnow)

class VacancySkill(Base):
    __tablename__ = "vacancy_skills"
    id = Column(Integer, primary_key=True, index=True)
    vacancy_id = Column(Integer, ForeignKey("vacancies.id"), index=True)
    skill_id = Column(Integer, ForeignKey("skills.id"), index=True)
    min_level = Column(Integer, default=3)

class AppMeta(Base):
    """Служебные отметки, например какие миграции данных уже выполнены."""
    __tablename__ = "app_meta"
    key = Column(String, primary_key=True)
    value = Column(String)

Base.metadata.create_all(bind=engine)