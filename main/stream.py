import httpx
import streamlit as st

st.set_page_config(page_title="Agent Chat", layout="wide")
st.title("Agent Chat")

msg = st.text_area("Message")
mode = st.selectbox("Mode", ["auto", "coding", "research"])
allow_read = st.checkbox("Allow workspace read", value=False)
thread_id = st.text_input("Thread ID", value="streamlit-thread-1")

if st.button("Send") and msg.strip():
    payload = {
        "user_id": "u1",
        "message": msg,
        "mode": mode,
        "thread_id": thread_id,
        "allow_workspace_read": allow_read,
    }
    with httpx.Client(timeout=300.0) as client:
        r = client.post("http://127.0.0.1:8000/chat", json=payload)
        r.raise_for_status()
        body = r.json()

    reply = body.get("reply", {})
    md = reply.get("reply", "") if isinstance(reply, dict) else str(reply)
    st.markdown(md)
    if isinstance(reply, dict) and reply.get("test_result"):
        with st.expander("Test Output"):
            st.code(reply["test_result"])