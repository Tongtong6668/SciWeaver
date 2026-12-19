"""Private editorial defaults on a separate, Access-protected origin."""
import os
import sys
from pathlib import Path

import streamlit as st

from sciweaver.access import authorized
from sciweaver.ui.visitor import run

st.set_page_config(page_title="SciWeaver · 管理员", layout="wide")
deps = os.environ.get("SCIWEAVER_ADMIN_DEPS")
if deps and deps not in sys.path:
    sys.path.insert(0, deps)
if not authorized(st.context.headers):
    st.error("管理员身份未通过验证。请通过受保护的管理入口重新登录。")
    st.stop()

path = Path(os.environ["SCIWEAVER_ADMIN_FILE"]).with_name("publication_credits.txt")
credits = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
st.success("管理员工作区 · 已通过邮箱验证")
st.caption("发表定稿可使用专属编校署名。这里不读取访客稿件或密钥，AI 功能仍需使用自己的密钥。")
st.link_button("退出管理员登录", "/cdn-cgi/access/logout")
run(admin=credits)
