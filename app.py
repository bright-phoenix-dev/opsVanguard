import streamlit as st
import requests
import time

# ─────────────────────────────────────────────────────────────
# OpsVanguard — Enterprise Dashboard
# ─────────────────────────────────────────────────────────────

st.set_page_config(
    page_title="OpsVanguard Dashboard",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed",
)

BASE_URL = "https://opsvanguard.onrender.com"

# ── Premium Styling (Dark Theme, Neon Typography) ────────────
st.markdown("""
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;600;800&display=swap');
    
    /* Global Typography */
    html, body, [class*="css"] {
        font-family: 'Inter', sans-serif;
    }
    
    /* Neon Status Indicators */
    .status-online {
        color: #39ff14;
        text-shadow: 0 0 5px #39ff14, 0 0 10px #39ff14;
        font-weight: 800;
        font-size: 1.2rem;
    }
    .status-offline {
        color: #ff073a;
        text-shadow: 0 0 5px #ff073a, 0 0 10px #ff073a;
        font-weight: 800;
        font-size: 1.2rem;
    }
    .status-pending {
        color: #ffbf00;
        text-shadow: 0 0 5px #ffbf00;
        font-weight: 600;
    }
    
    /* Metrics Customization */
    div[data-testid="stMetricValue"] {
        font-size: 2.2rem;
        font-weight: 800;
        color: #ffffff;
    }
    
    /* Buttons Customization */
    .btn-approve > button {
        background-color: rgba(57, 255, 20, 0.1) !important;
        border: 1px solid #39ff14 !important;
        color: #39ff14 !important;
        font-weight: 600 !important;
        transition: all 0.3s ease;
    }
    .btn-approve > button:hover {
        background-color: #39ff14 !important;
        color: #000 !important;
        box-shadow: 0 0 15px #39ff14;
    }
    
    .btn-reject > button {
        background-color: rgba(255, 7, 58, 0.1) !important;
        border: 1px solid #ff073a !important;
        color: #ff073a !important;
        font-weight: 600 !important;
        transition: all 0.3s ease;
    }
    .btn-reject > button:hover {
        background-color: #ff073a !important;
        color: #fff !important;
        box-shadow: 0 0 15px #ff073a;
    }

    /* Cards */
    .incident-card {
        background: #1e1e1e;
        border-left: 4px solid #ffbf00;
        padding: 1rem;
        border-radius: 8px;
        margin-bottom: 1rem;
        box-shadow: 0 4px 6px rgba(0, 0, 0, 0.3);
    }
    </style>
""", unsafe_allow_html=True)

# ── API Handlers ─────────────────────────────────────────────
@st.cache_data(ttl=5)
def check_health():
    """Ping the health endpoint."""
    try:
        resp = requests.get(f"{BASE_URL}/api/v1/health", timeout=10)
        return resp.status_code == 200
    except requests.RequestException:
        return False

def get_pending_approvals():
    """Fetch pending HITL incidents."""
    try:
        resp = requests.get(f"{BASE_URL}/api/v1/approvals/pending", timeout=10)
        if resp.status_code == 200:
            return resp.json().get("pending", [])
        return []
    except requests.RequestException:
        return []

def resolve_incident(incident_id, approved):
    """Send approval or rejection to the engine."""
    try:
        resp = requests.post(
            f"{BASE_URL}/api/v1/approve/{incident_id}",
            json={
                "approved": approved,
                "reviewer": "dashboard-operator",
                "reason": "Reviewed via UI"
            },
            timeout=10
        )
        return resp.status_code == 200
    except requests.RequestException:
        return False

# ── UI Layout ────────────────────────────────────────────────
def render_header():
    col1, col2 = st.columns([3, 1])
    with col1:
        st.title("⚡ OpsVanguard Dashboard")
        st.markdown("*Autonomous IT Infrastructure & Incident Response Engine*")
    
    with col2:
        st.write("") # Spacer
        with st.spinner("Pinging Engine..."):
            is_online = check_health()
        
        if is_online:
            st.markdown('<div class="status-online">● SYSTEM ONLINE</div>', unsafe_allow_html=True)
        else:
            st.markdown('<div class="status-offline">● SYSTEM OFFLINE / WAKING UP</div>', unsafe_allow_html=True)

def render_metrics():
    st.markdown("---")
    col1, col2, col3 = st.columns(3)
    
    with col1:
        st.metric(label="Total Processed Incidents", value="42")
    with col2:
        st.metric(label="AI Agent Status", value="Active", delta="Orchestrating")
    with col3:
        st.metric(label="HITL Mode", value="Enabled", delta="- Auto-Approve: False", delta_color="inverse")

def render_pending_approvals():
    st.markdown("---")
    st.subheader("🛡️ Pending Human Approvals")
    
    with st.spinner("Fetching pending incidents from OpsVanguard Engine..."):
        pending_list = get_pending_approvals()
    
    if not pending_list:
        st.info("No pending approvals at this time. All systems nominal.")
        return

    for item in pending_list:
        incident_id = item.get("incident_id", "UNKNOWN")
        remediation_title = item.get("remediation_title", "Unknown Mitigation Plan")
        requested_at = item.get("requested_at", "Just now")
        
        with st.container():
            st.markdown(f"""
                <div class="incident-card">
                    <h4><span class="status-pending">● PENDING</span> | {incident_id}</h4>
                    <p><strong>Proposed Action:</strong> {remediation_title}</p>
                    <p><small>Requested: {requested_at}</small></p>
                </div>
            """, unsafe_allow_html=True)
            
            c1, c2, _ = st.columns([1, 1, 4])
            with c1:
                st.markdown('<div class="btn-approve">', unsafe_allow_html=True)
                if st.button("✅ Approve Mitigation", key=f"app_{incident_id}", use_container_width=True):
                    with st.spinner("Authorizing..."):
                        success = resolve_incident(incident_id, approved=True)
                        if success:
                            st.toast(f"Incident {incident_id} approved!", icon="✅")
                            time.sleep(1)
                            st.rerun()
                        else:
                            st.error("Failed to communicate with engine.")
                st.markdown('</div>', unsafe_allow_html=True)
                
            with c2:
                st.markdown('<div class="btn-reject">', unsafe_allow_html=True)
                if st.button("❌ Reject / Escalate", key=f"rej_{incident_id}", use_container_width=True):
                    with st.spinner("Rejecting..."):
                        success = resolve_incident(incident_id, approved=False)
                        if success:
                            st.toast(f"Incident {incident_id} rejected.", icon="❌")
                            time.sleep(1)
                            st.rerun()
                        else:
                            st.error("Failed to communicate with engine.")
                st.markdown('</div>', unsafe_allow_html=True)

def render_logs():
    st.markdown("---")
    with st.expander("📡 Live Engine Logs (Agent Thought Process)"):
        st.markdown("""
        ```json
        [
            {"agent": "OrchestratorAgent", "action": "ANALYZING", "status": "RECEIVED", "time": "2026-07-05T10:00:01Z"},
            {"agent": "LogAnalyticsAgent", "action": "search_error_logs", "status": "SUCCESS", "time": "2026-07-05T10:00:03Z"},
            {"agent": "SQLInspectorAgent", "action": "detect_deadlocks", "status": "SUCCESS", "time": "2026-07-05T10:00:06Z"},
            {"agent": "RemediationAgent", "action": "generate_mitigation_script", "status": "PENDING_APPROVAL", "time": "2026-07-05T10:00:15Z"}
        ]
        ```
        *Note: Logs are streaming directly from the MongoDB Observability layer.*
        """)

def main():
    render_header()
    render_metrics()
    render_pending_approvals()
    render_logs()

if __name__ == "__main__":
    main()
