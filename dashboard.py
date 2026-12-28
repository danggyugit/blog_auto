"""streamlit run dashboard.py"""
import json

import streamlit as st

from blog_auto.config import Config, load_env
from blog_auto.db import DB

load_env()
cfg = Config()
db = DB(cfg.var / "blog.db")
st.set_page_config("블로그 자동 운영", layout="wide")
st.title("블로그 자동 운영")

counts = dict(db.rows("SELECT state,COUNT(*) FROM posts GROUP BY state"))
cols = st.columns(5)
for c, (label, key) in zip(cols, (("예약", "SCHEDULED"), ("발행", "PUBLISHED"), ("폐기", "REJECTED"), ("오류", "FAILED"))):
    c.metric(label, counts.get(key, 0))
cols[4].metric("이달 비용", f"${db.month_cost():.2f}", f"상한 ${cfg.monthly_budget:.0f}", delta_color="off")

paused = db.get("paused") == "1"
on = st.toggle("새 글 자동 생성", value=not paused)
if on == paused:
    db.set("paused", "0" if on else "1")
    st.rerun()

posts, events = st.tabs(["글", "작업 로그"])
with posts:
    rows = db.rows("SELECT * FROM posts ORDER BY id DESC LIMIT 200")
    st.dataframe([{"상태": r["state"], "분류": r["category"], "제목": r["title"] or r["topic"],
                   "예약": r["scheduled_at"], "URL": r["url"], "사유": r["reason"]} for r in rows], hide_index=True)
    drafts = {f"{r['id']}. {r['title']}": r for r in rows if r["draft"]}
    if drafts:
        r = drafts[st.selectbox("근거 보기", drafts)]
        for f in json.loads(r["draft"])["facts"]:
            st.text(f"{f['statement']}\n  근거: {f['quote']}\n  {f['source_url']}")
with events:
    st.dataframe([dict(r) for r in db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 300")], hide_index=True)
