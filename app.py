import streamlit as st
import os
from backend_handler import BackendHandler

# Page config
st.set_page_config(
    page_title="AI Reel Auditor",
    page_icon="📱",
    layout="centered"
)

# Custom CSS - Reckitt Energy Pink theme with card layout
st.markdown("""
    <style>
    .stApp {
        background-color: #F8F9FA;
    }
    .main .block-container {
        max-width: 1000px;
        padding-top: 3rem;
        padding-bottom: 3rem;
    }
    .stButton>button {
        background-color: #E91E63;
        color: white;
        border: none;
        border-radius: 8px;
        padding: 0.75rem 2rem;
        font-weight: 600;
        font-size: 1rem;
        width: 100%;
    }
    .stButton>button:hover {
        background-color: #C2185B;
    }
    .stTextInput>div>div>input {
        border: 2px solid #E0E0E0;
        border-radius: 8px;
        background-color: white;
        padding: 0.75rem;
        font-size: 1rem;
        color: #333 !important;
    }
    .stTextInput>div>div>input:focus {
        border-color: #E91E63;
        color: #333 !important;
    }
    .stSelectbox > div > div > select {
        border: 2px solid #E0E0E0;
        border-radius: 8px;
        background-color: white;
        padding: 0.75rem;
        font-size: 1rem;
        color: #333 !important;
    }
    .stSelectbox > div > div > select:focus {
        border-color: #E91E63;
    }
    .stSuccess, .stWarning, .stError {
        margin-top: 0.75rem;
        border-radius: 6px;
        font-size: 0.85rem;
    }
    /* Alert text black */
    div[data-testid="stAlert"],
    div[data-testid="stAlertContainer"] {
        color: #000000 !important;
    }
    div[data-testid="stAlert"] *,
    div[data-testid="stAlertContainer"] * {
        color: #000000 !important;
    }
    /* Warning background amber */
    div[data-testid="stAlert"]:has([data-testid="stAlertContentWarning"]),
    div[data-testid="stAlertContainer"]:has([data-testid="stAlertContentWarning"]) {
        background-color: #FFC107 !important;
    }
    /* Download PDF button pink */
    .stDownloadButton > button {
        background-color: #E91E63;
        color: white;
        border: none;
        border-radius: 8px;
        font-weight: 600;
    }
    .stDownloadButton > button:hover {
        background-color: #C2185B;
        color: white;
    }
    </style>
""", unsafe_allow_html=True)

# Header
st.markdown("""
    <div style='background: white; border-radius: 16px; padding: 3rem; box-shadow: 0 4px 24px rgba(0, 0, 0, 0.06); border: 1px solid #F0F0F0;'>
        <div style='text-align: center; margin-bottom: 2rem;'>
            <h1 style='color: #E91E63; font-size: 2.25rem; margin: 0; font-weight: 700;'>
                AI Reel Auditor
            </h1>
            <p style='color: #666; font-size: 1rem; margin-top: 0.5rem;'>
                Paste an Instagram URL to analyze
            </p>
        </div>
""", unsafe_allow_html=True)

# Brand/Product Selection
st.markdown("<div style='margin-bottom: 0.5rem;'></div>", unsafe_allow_html=True)
st.markdown("<div style='color: #333; font-weight: 600; margin-bottom: 0.75rem; font-size: 1rem;'>Select Brand / Product</div>", unsafe_allow_html=True)

brand_options = [
    "Lizol LBC",
    "Lizol DFC",
    "Lizol DKC",
    "Dettol WMC",
    "Dettol DKG",
    "Dettol DAL",
    "Harpic Flushmatic"
]

selected_brand = st.selectbox(
    "Brand / Product",
    brand_options,
    index=0,
    key="brand_selector",
    label_visibility="collapsed"
)

final_brand = selected_brand

# Instagram URL Input
st.markdown("<div style='margin: 1.5rem 0 1rem;'></div>", unsafe_allow_html=True)
st.markdown("<div style='color: #333; font-weight: 600; margin-bottom: 0.75rem; font-size: 1rem;'>Instagram URL</div>", unsafe_allow_html=True)

st.markdown("<div style='color: #666; font-weight: 500; margin-bottom: 0.5rem; font-size: 0.85rem;'>Instagram URL</div>", unsafe_allow_html=True)
instagram_url = st.text_input(
    "Instagram URL",
    placeholder="https://www.instagram.com/p/...",
    key="instagram_url",
    label_visibility="collapsed"
)

if instagram_url:
    if "instagram.com" in instagram_url.lower():
        st.success("✅ Valid Instagram URL")
    else:
        st.warning("⚠️ Please enter a valid Instagram URL")

st.markdown("<div style='margin: 2rem 0;'></div>", unsafe_allow_html=True)

# Process button
st.markdown("<div style='margin: 2rem 0 1rem;'></div>", unsafe_allow_html=True)

if st.button("Process", use_container_width=True):
    if instagram_url:
        # Initialize handler
        handler = BackendHandler(pdf_output_dir=r"C:\Users\IT Analytics\OneDrive - Reckitt\AI Reel Audit")

        # Process Instagram URL
        with st.spinner(f"Processing Instagram URL for {final_brand}... This may take a few minutes."):
            result = handler.process_instagram_url(instagram_url, product=final_brand)

        if result["success"]:
            # Check if PDF already exists
            if "already existed" in result['message'].lower():
                st.warning(f"⚠️ {result['message']}")
            else:
                st.success(f"✅ {result['message']}")

            # Provide download link
            with open(result['pdf_path'], 'rb') as pdf_file:
                st.download_button(
                    label="Download PDF",
                    data=pdf_file,
                    file_name=os.path.basename(result['pdf_path']),
                    mime="application/pdf"
                )
        else:
            st.error(f"❌ {result['message']}")
    else:
        st.warning("⚠️ Please enter an Instagram URL before processing.")

# Close card div
st.markdown("</div>", unsafe_allow_html=True)
st.markdown("<div style='margin-top: 2rem;'></div>", unsafe_allow_html=True)
