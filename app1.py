import streamlit as st
from pathlib import Path
import tkinter as tk
from tkinter import filedialog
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
    div[data-testid="stVerticalBlock"] > div > div > button {
        padding: 0.75rem 1rem;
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
    .stFileUploader {
        border: 2px dashed #E0E0E0;
        border-radius: 8px;
        background-color: #FAFAFA;
        padding: 1.5rem;
    }
    .stFileUploader label {
        display: none;
    }
    .stFileUploader > div {
        background-color: transparent !important;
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
    .stRadio > div {
        flex-direction: row;
        gap: 2rem;
    }
    .stRadio > div > label {
        margin-right: 1rem;
        cursor: pointer;
    }
    .stRadio > div > label > div {
        display: flex;
        align-items: center;
        gap: 0.5rem;
        font-size: 1rem;
        font-weight: 500;
        color: #333;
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
                Upload MP4 files from your computer or paste an Instagram URL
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

# Initialize session state
if 'folder_path' not in st.session_state:
    st.session_state.folder_path = ""
if 'upload_method' not in st.session_state:
    st.session_state.upload_method = "computer"

# Upload method selection (mutually exclusive)
st.markdown("<div style='margin: 1.5rem 0 1rem;'></div>", unsafe_allow_html=True)
st.markdown("<div style='color: #333; font-weight: 600; margin-bottom: 0.75rem; font-size: 1rem;'>Select Upload Method</div>", unsafe_allow_html=True)
upload_method = st.radio(
    "Select upload method",
    ["📁 Upload from Computer", "🔗 Instagram URL"],
    key="upload_method",
    label_visibility="collapsed",
    horizontal=True
)

def update_folder_path():
    st.session_state.folder_path = st.session_state.folder_path_input

# Show appropriate section based on upload method
st.markdown("<div style='margin: 2rem 0 1.5rem; border-top: 1px solid #F0F0F0;'></div>", unsafe_allow_html=True)

if upload_method == "📁 Upload from Computer":
    st.markdown("<div style='color: #333; font-weight: 600; margin-bottom: 0.75rem; font-size: 1rem;'>Upload from Computer</div>", unsafe_allow_html=True)
    
    # Folder path input with browse button
    st.markdown("<div style='color: #666; font-weight: 500; margin-bottom: 0.5rem; font-size: 0.85rem;'>Folder path</div>", unsafe_allow_html=True)
    
    col_path, col_browse = st.columns([3, 1])
    
    with col_path:
        folder_path = st.text_input(
            "folder_path_input",
            placeholder="C:/Users/YourName/Downloads",
            value=st.session_state.folder_path,
            key="folder_path_input",
            on_change=update_folder_path,
            label_visibility="collapsed"
        )
    
    with col_browse:
        if st.button("Browse", key="browse_folder", use_container_width=True):
            try:
                root = tk.Tk()
                root.withdraw()
                root.attributes('-topmost', True)
                selected_folder = filedialog.askdirectory(title="Select a folder")
                root.destroy()
                
                if selected_folder:
                    st.session_state.folder_path = selected_folder
                    st.rerun()
            except Exception as e:
                st.error(f"Could not open folder picker: {e}")
    
    st.markdown("<div style='color: #666; font-weight: 500; margin: 1.25rem 0 0.5rem; font-size: 0.85rem;'>Or upload MP4 files</div>", unsafe_allow_html=True)
    
    uploaded_files = st.file_uploader(
        "Select MP4 files",
        accept_multiple_files=True,
        type=["mp4"],
        key="file_uploader",
        label_visibility="collapsed"
    )
    
    st.markdown("<div style='text-align: center; color: #999; font-size: 0.75rem; margin-top: 0.75rem;'>Only .mp4 files allowed • 200MB per file</div>", unsafe_allow_html=True)
    
    # Use session state if available
    final_folder_path = st.session_state.get('folder_path', folder_path)
    
    if final_folder_path:
        if Path(final_folder_path).exists():
            st.success(f"✅ Folder selected")
        else:
            st.warning(f"⚠️ Folder not found")
    
    if uploaded_files:
        st.success(f"✅ {len(uploaded_files)} MP4 file(s) selected")
    
    # Reset Instagram URL when computer is selected
    if 'instagram_url' in st.session_state:
        st.session_state.instagram_url = ""
    instagram_url = ""

else:  # From Instagram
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
    
    # Reset computer inputs when Instagram is selected
    if 'folder_path' in st.session_state:
        st.session_state.folder_path = ""
    folder_path = ""
    uploaded_files = None
    final_folder_path = ""

st.markdown("<div style='margin: 2rem 0;'></div>", unsafe_allow_html=True)

# Process button
st.markdown("<div style='margin: 2rem 0 1rem;'></div>", unsafe_allow_html=True)

if st.button("Process uploads", use_container_width=True):
    # Initialize handler
    handler = BackendHandler(pdf_output_dir="PDF")

    # Determine what to process based on upload method
    if upload_method == "🔗 Instagram URL":
        if instagram_url:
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
    
    else:  # From your computer
        if final_folder_path:
            # Process local folder
            with st.spinner(f"Processing local folder for {final_brand}... This may take several minutes."):
                result = handler.process_local_folder(final_folder_path, product=final_brand)

            if result["success"]:
                # Check if PDFs already exist
                if "already existed" in result['message'].lower():
                    st.warning(f"⚠️ {result['message']}")
                else:
                    st.success(f"✅ {result['message']}")
                if result["pdf_paths"]:
                    for pdf_path in result["pdf_paths"]:
                        with open(pdf_path, 'rb') as pdf_file:
                            st.download_button(
                                label=f"Download {os.path.basename(pdf_path)}",
                                data=pdf_file,
                                file_name=os.path.basename(pdf_path),
                                mime="application/pdf",
                                key=f"download_{pdf_path}"
                            )
            else:
                st.error(f"❌ {result['message']}")

        elif uploaded_files:
            # Process uploaded files
            with st.spinner(f"Processing uploaded MP4 files for {final_brand}... This may take several minutes."):
                result = handler.process_uploaded_files(uploaded_files, product=final_brand)

            if result["success"]:
                # Check if PDFs already exist
                if "already existed" in result['message'].lower():
                    st.warning(f"⚠️ {result['message']}")
                else:
                    st.success(f"✅ {result['message']}")
                if result["pdf_paths"]:
                    for pdf_path in result["pdf_paths"]:
                        with open(pdf_path, 'rb') as pdf_file:
                            st.download_button(
                                label=f"Download {os.path.basename(pdf_path)}",
                                data=pdf_file,
                                file_name=os.path.basename(pdf_path),
                                mime="application/pdf",
                                key=f"download_{pdf_path}"
                            )
            else:
                st.error(f"❌ {result['message']}")

        else:
            st.warning("⚠️ Please provide a folder path or upload MP4 files before processing.")

# Close card div
st.markdown("</div>", unsafe_allow_html=True)
st.markdown("<div style='margin-top: 2rem;'></div>", unsafe_allow_html=True)


