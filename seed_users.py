from database import SessionLocal, User, Skill, UserSkill

def seed_data():
    db = SessionLocal()
    
    if db.query(User).first():
        print("Пользователь уже существует.")
        db.close()
        return

    user = User(email="student@example.com", name="Иван Студентов")
    db.add(user)
    db.commit()

    skills_to_add = {
        "Python": 4,
        "SQL": 3,
        "Git": 5,
        "C++": 2
    }

    for skill_name, level in skills_to_add.items():
        skill = db.query(Skill).filter(Skill.name == skill_name).first()
        if skill:
            user_skill = UserSkill(user_id=user.id, skill_id=skill.id, level=level)
            db.add(user_skill)
    
    db.commit()
    db.close()
    print("Тестовый пользователь 'Иван Студентов' создан с навыками: Python(4), SQL(3), Git(5), C++(2).")

if __name__ == "__main__":
    seed_data()