import json
import os

from sqlalchemy import text

from db import make_engine

# Use an online database if one is set, otherwise a local file
engine = make_engine()


def read_json(name):
    with open(f"data/{name}", encoding="utf-8") as f:
        return json.load(f)


restaurants = read_json("restaurants.json")
dishes = read_json("dishes.json")

# A database column cannot hold a Python list, so join it into one string
for dish in dishes:
    dish["allergens"] = ",".join(dish["allergens"])

with engine.begin() as db:
    db.execute(text("DROP TABLE IF EXISTS dishes"))
    db.execute(text("DROP TABLE IF EXISTS restaurants"))

    db.execute(text("""
        CREATE TABLE restaurants (
            id TEXT PRIMARY KEY, name TEXT, city TEXT, cuisine TEXT,
            description TEXT, lat DOUBLE PRECISION, lng DOUBLE PRECISION, rating DOUBLE PRECISION,
            open_hours TEXT, is_open BOOLEAN, price_band INTEGER
        )
    """))
    db.execute(text("""
        CREATE TABLE dishes (
            id TEXT PRIMARY KEY, restaurant_id TEXT REFERENCES restaurants(id),
            name TEXT, veg_type TEXT, jain_friendly BOOLEAN,
            spice_level INTEGER, allergens TEXT, price INTEGER,
            prep_minutes INTEGER, rating REAL
        )
    """))

    db.execute(text("""
        INSERT INTO restaurants VALUES (:id, :name, :city, :cuisine, :description,
            :lat, :lng, :rating, :open_hours, :is_open, :price_band)
    """), restaurants)
    db.execute(text("""
        INSERT INTO dishes VALUES (:id, :restaurant_id, :name, :veg_type, :jain_friendly,
            :spice_level, :allergens, :price, :prep_minutes, :rating)
    """), dishes)

    # Check that everything arrived
    for table in ("restaurants", "dishes"):
        count = db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar()
        print(table, count)

