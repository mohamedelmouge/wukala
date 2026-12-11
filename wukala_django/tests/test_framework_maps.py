"""Framework-aware code maps (ported from tests/test_framework_maps.py).

His steering was "اهم حاجه الخرايط لكل حاجه ف اللغات و الفريمورك": every stack
team's map has to understand that framework's own shapes - Django models and
routes, FastAPI and Flask endpoints, React components and Express routes,
Laravel routes and models, Flutter widgets, Kotlin activities and composables -
and the map has to stay bounded so it can go into a prompt.
"""
import json
from pathlib import Path

import pytest

from wk_runs.codemap import build_map, map_file, map_python
from wk_teams.stacks import _STACKS, detect_stack, extract_stack_tag, profile_for


def test_django_models_and_routes():
    out = "\n".join(map_python(
        "import django\n"
        "class Habit(models.Model):\n"
        "    name = models.CharField(max_length=50)\n"
        "    streak = models.IntegerField()\n"
    ))
    assert "model Habit(fields: name, streak)" in out
    urls = "\n".join(map_python(
        "from django.urls import path\n"
        "from . import views\n"
        "path('habits/', views.list_habits)\n"
        "path('add/', views.add_habit)\n"
    ))
    assert "route 'habits/' -> views.list_habits" in urls
    assert "route 'add/' -> views.add_habit" in urls


def test_fastapi_and_flask_endpoints():
    out = "\n".join(map_python(
        "from fastapi import FastAPI\n"
        "app = FastAPI()\n"
        "@app.get('/items')\n"
        "def list_items(q):\n    pass\n"
        "@app.post('/items')\n"
        "def create_item():\n    pass\n"
    ))
    assert "endpoint GET /items -> list_items(q)" in out
    assert "endpoint POST /items -> create_item()" in out
    flask = "\n".join(map_python(
        "@app.route('/home')\n"
        "def home():\n    pass\n"
    ))
    assert "endpoint ROUTE /home -> home()" in flask


def test_react_components_and_express_routes():
    out = "\n".join(map_file(Path("App.tsx"),
        "import { useState } from 'react'\n"
        "export default function HabitList() {}\n"
        "function HabitCard(props) {}\n"
        "const api = 1\n"))
    assert "component HabitList" in out
    assert "component HabitCard" in out
    node = "\n".join(map_file(Path("server.js"),
        "const express = require('express')\n"
        "app.get('/api/habits', handler)\n"
        "router.post('/api/habits', create)\n"))
    assert "endpoint get /api/habits" in node
    assert "endpoint post /api/habits" in node


def test_laravel_routes_and_models():
    out = "\n".join(map_file(Path("web.php"),
        "<?php\nRoute::get('/habits', [HabitController::class, 'index']);\n"
        "Route::post('/habits', [HabitController::class, 'store']);\n"))
    assert "endpoint get /habits" in out
    assert "endpoint post /habits" in out
    model = "\n".join(map_file(Path("Habit.php"),
        "<?php\nuse App\\Models\\Model;\n"
        "class Habit extends Model {\n}\n"))
    assert "model Habit" in model


def test_flutter_widgets():
    out = "\n".join(map_file(Path("main.dart"),
        "import 'package:flutter/material.dart';\n"
        "class MyApp extends StatelessWidget {\n}\n"
        "class HomeScreen extends StatefulWidget {\n}\n"
        "class HabitStore {\n}\n"))
    assert "widget MyApp (StatelessWidget)" in out
    assert "widget HomeScreen (StatefulWidget)" in out
    assert "class HabitStore" in out
    assert "widget HabitStore" not in out


def test_kotlin_activities_and_composables():
    out = "\n".join(map_file(Path("MainActivity.kt"),
        "package com.example.habits\n"
        "import android.os.Bundle\n"
        "class MainActivity : AppCompatActivity() {\n}\n"
        "@Composable\n"
        "fun HabitScreen(store: HabitStore) {\n}\n"
        "fun helper(x: Int) {\n}\n"
        "class HabitStore {\n}\n"))
    assert "package com.example.habits" in out
    assert "activity MainActivity" in out
    assert "composable HabitScreen" in out
    assert "def helper" in out
    assert "class HabitStore" in out
    # no duplicated generic lines for the activity/composable
    assert "class MainActivity" not in out
    assert "def HabitScreen" not in out


def test_android_team_detection_and_tag():
    assert detect_stack("تطبيق أندرويد للعادات") == "android"
    assert detect_stack("android app in kotlin") == "android"
    assert detect_stack("تطبيق موبايل فلاتر") == "flutter"  # flutter stays
    key, cleaned = extract_stack_tag("تطبيق #أندرويد للعادات")
    assert key == "android" and "#أندرويد" not in cleaned
    key, _ = extract_stack_tag("app #kotlin please")
    assert key == "android"
    profile = profile_for("android")
    assert len(profile.members) >= 3
    assert any("ViewModel" in m.title_en for m in profile.members)
    assert len(_STACKS) == 9


def test_map_bounded_with_framework_lines(tmp_path):
    for i in range(70):
        (tmp_path / f"m{i}.py").write_text(
            f"class ModelNumber{i}(models.Model):\n"
            + "".join(f"    field_{j} = models.IntegerField()\n" for j in range(6)),
            encoding="utf-8",
        )
    text = build_map(tmp_path)
    assert len(text) < 5000
    assert "truncated" in text
