"""Public entry point. Do not route public traffic to the local app.py."""
import streamlit as st

from sciweaver.ui.visitor import run

st.set_page_config(page_title="SciWeaver · 科学写作", layout="wide")
run()
