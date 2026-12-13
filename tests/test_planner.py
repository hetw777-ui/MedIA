from app.planner import demo_plan


def test_existing_question_stays_the_hook():
    plan = demo_plan("Pourquoi l'intelligence artificielle change les jeux ?", "videos", "ego", "", None)
    first = plan["sentences"][0]["display_text"]
    assert first.startswith("Pourquoi")
    assert "sur Pourquoi" not in first
    assert all("sur Pourquoi" not in item["display_text"] for item in plan["sentences"])
