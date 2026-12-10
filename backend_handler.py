import os
import sys
import shutil
from datetime import datetime
from pathlib import Path
import yt_dlp

# Import from existing backend files
from moderator import (
    download_reel,
    process_single_reel,
    extract_shortcode,
    Groq,
    load_dotenv
)
from pdf_insta import (
    load_creator_data,
    download_reels_from_df,
    extract_shortcode as extract_shortcode_pdf
)

load_dotenv()

class BackendHandler:
    """Handler to integrate frontend with backend processing."""

    def __init__(self, pdf_output_dir="PDF"):
        self.pdf_output_dir = pdf_output_dir
        os.makedirs(pdf_output_dir, exist_ok=True)

    def normalize_brand_name(self, brand):
        """
        Normalize brand name from frontend to format expected by moderator.py.

        Args:
            brand: Brand name from frontend (e.g., "Lizol LBC", "Dettol WMC")

        Returns:
            str: Normalized brand name (e.g., "LBC", "Dettol_WMC")
        """
        brand_lower = brand.lower()

        # Lizol brands
        if "lizol" in brand_lower:
            if "lbc" in brand_lower:
                return "LBC"
            elif "dfc" in brand_lower:
                return "DFC"
            elif "dkc" in brand_lower:
                return "DKC"
            else:
                return brand

        # Dettol brands
        if "dettol" in brand_lower:
            if "wmc" in brand_lower:
                return "Dettol_WMC"
            elif "dkg" in brand_lower:
                return "Dettol_DKG"
            elif "dal" in brand_lower:
                return "DAL"
            else:
                return "Dettol"

        # Harpic brands
        if "harpic" in brand_lower:
            if "flushmatic" in brand_lower:
                return "Harpic_Flushmatic"
            else:
                return "Harpic"

        # Finish
        if "finish" in brand_lower:
            return "Finish"

        # Return as-is if no match
        return brand

    def download_with_yt_dlp(self, url, target_dir="temp_reel"):
        """
        Download Instagram video using yt_dlp (more reliable than instaloader).

        Args:
            url: Instagram reel/post URL
            target_dir: Directory to save downloaded video

        Returns:
            str: Path to downloaded video or None if failed
        """
        try:
            # Extract shortcode from URL
            import re
            match = re.search(r'/(?:reel|reels|p)/([A-Za-z0-9_-]+)', url)
            if not match:
                print(f"Could not extract shortcode from URL: {url}")
                return None

            shortcode = match.group(1)
            print(f"Extracted shortcode: {shortcode}")

            # Create target directory
            os.makedirs(target_dir, exist_ok=True)

            # yt_dlp options
            output_path = os.path.join(target_dir, f"{shortcode}.mp4")
            ydl_opts = {
                "outtmpl": output_path,
                "format": "mp4/best",
                "quiet": True,
                "no_warnings": True,
                "overwrites": False,
            }

            print(f"Downloading video using yt_dlp from {url}...")
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])

            # Check if file was downloaded
            if os.path.exists(output_path):
                print(f"Successfully downloaded: {output_path}")
                return output_path
            else:
                print(f"Download completed but file not found at: {output_path}")
                return None

        except Exception as e:
            print(f"Error downloading with yt_dlp: {e}")
            return None

    def process_instagram_url(self, url, product="Instagram"):
        """
        Process a single Instagram URL.
        First tries yt_dlp (more reliable), falls back to instaloader if needed.

        Args:
            url: Instagram reel/post URL
            product: Product name for folder organization

        Returns:
            dict: {"success": bool, "pdf_path": str, "message": str}
        """
        try:
            print(f"\nProcessing Instagram URL: {url}")

            # Normalize brand name
            normalized_product = self.normalize_brand_name(product)
            print(f"Normalized product name: {normalized_product}")

            # Extract shortcode and check if PDF already exists
            # shortcode = extract_shortcode(url)
            # pdf_path = os.path.join(self.pdf_output_dir, normalized_product, f"{shortcode}.pdf")

            # if os.path.exists(pdf_path):
            #     print(f"PDF already exists: {pdf_path}")
            #     return {
            #         "success": True,
            #         "pdf_path": pdf_path,
            #         "message": f"PDF already existed for this video. No need to process again."
            #     }

            # # Try yt_dlp first (more reliable)
            print("Attempting download with yt_dlp...")
            video_path = self.download_with_yt_dlp(url, target_dir="temp_reel")

            # If yt_dlp fails, try instaloader as fallback
            if not video_path or not os.path.exists(video_path):
                print("yt_dlp failed, trying instaloader as fallback...")
                try:
                    video_path = download_reel(url, target_dir="temp_reel")
                except Exception as e:
                    print(f"Instaloader also failed: {e}")
                    return {
                        "success": False,
                        "pdf_path": None,
                        "message": f"Failed to download video from URL using both yt_dlp and instaloader. Please download manually and use 'Upload from Computer' option."
                    }

            if not video_path or not os.path.exists(video_path):
                return {
                    "success": False,
                    "pdf_path": None,
                    "message": f"Failed to download video from URL: {url}"
                }

            # Process the downloaded reel using moderator.py
            result = process_single_reel(video_path, normalized_product, self.pdf_output_dir)

            # Get PDF path
            shortcode = extract_shortcode(url)
            pdf_path = os.path.join(self.pdf_output_dir, normalized_product, f"{shortcode}.pdf")

            if result and os.path.exists(pdf_path):
                return {
                    "success": True,
                    "pdf_path": pdf_path,
                    "message": f"Successfully processed Instagram URL. PDF generated at {pdf_path}"
                }
            else:
                return {
                    "success": False,
                    "pdf_path": None,
                    "message": "Processing completed but PDF not found"
                }

        except Exception as e:
            return {
                "success": False,
                "pdf_path": None,
                "message": f"Error processing Instagram URL: {str(e)}"
            }
        finally:
            # Cleanup temp folder
            if os.path.exists("temp_reel"):
                shutil.rmtree("temp_reel")

    def process_local_folder(self, folder_path, product="Local"):
        """
        Process all MP4 files in a local folder.

        Args:
            folder_path: Path to local folder
            product: Product name for folder organization

        Returns:
            dict: {"success": bool, "pdf_paths": list, "message": str}
        """
        try:
            print(f"\nProcessing local folder: {folder_path}")

            # Normalize brand name
            normalized_product = self.normalize_brand_name(product)
            print(f"Normalized product name: {normalized_product}")

            if not os.path.exists(folder_path):
                return {
                    "success": False,
                    "pdf_paths": [],
                    "message": f"Folder not found: {folder_path}"
                }

            # Find all MP4 files
            mp4_files = [f for f in os.listdir(folder_path) if f.endswith('.mp4')]

            if not mp4_files:
                return {
                    "success": False,
                    "pdf_paths": [],
                    "message": f"No MP4 files found in {folder_path}"
                }

            print(f"Found {len(mp4_files)} MP4 files")

            pdf_paths = []
            successful = 0
            failed = 0
            already_existed = 0

            for mp4_file in mp4_files:
                video_path = os.path.join(folder_path, mp4_file)
                print(f"\nProcessing: {mp4_file}")

                # Check if PDF already exists
                shortcode = extract_shortcode(video_path)
                pdf_path = os.path.join(self.pdf_output_dir, normalized_product, f"{shortcode}.pdf")

                if os.path.exists(pdf_path):
                    print(f"PDF already exists: {pdf_path}")
                    pdf_paths.append(pdf_path)
                    already_existed += 1
                    continue

                # Process using moderator.py
                result = process_single_reel(video_path, normalized_product, self.pdf_output_dir)

                if result:
                    if os.path.exists(pdf_path):
                        pdf_paths.append(pdf_path)
                        successful += 1
                    else:
                        failed += 1
                else:
                    failed += 1

            # Create appropriate message
            if already_existed > 0 and successful == 0:
                message = f"Processed {len(mp4_files)} files. {already_existed} PDF(s) already existed."
            elif already_existed > 0:
                message = f"Processed {len(mp4_files)} files. {successful} newly generated, {already_existed} already existed, {failed} failed."
            else:
                message = f"Processed {len(mp4_files)} files. Success: {successful}, Failed: {failed}"

            return {
                "success": True,
                "pdf_paths": pdf_paths,
                "message": message
            }

        except Exception as e:
            return {
                "success": False,
                "pdf_paths": [],
                "message": f"Error processing local folder: {str(e)}"
            }

    def process_uploaded_files(self, uploaded_files, product="Uploaded"):
        """
        Process uploaded files from Streamlit file uploader.

        Args:
            uploaded_files: List of Streamlit uploaded file objects
            product: Product name for folder organization

        Returns:
            dict: {"success": bool, "pdf_paths": list, "message": str}
        """
        try:
            print(f"\nProcessing {len(uploaded_files)} uploaded files")

            # Normalize brand name
            normalized_product = self.normalize_brand_name(product)
            print(f"Normalized product name: {normalized_product}")

            # Create temp directory for uploaded files
            temp_dir = "temp_uploads"
            os.makedirs(temp_dir, exist_ok=True)

            pdf_paths = []
            successful = 0
            failed = 0
            already_existed = 0

            for uploaded_file in uploaded_files:
                # Save uploaded file to temp directory
                temp_path = os.path.join(temp_dir, uploaded_file.name)
                with open(temp_path, 'wb') as f:
                    f.write(uploaded_file.getbuffer())

                print(f"\nProcessing uploaded file: {uploaded_file.name}")

                # Check if PDF already exists
                shortcode = extract_shortcode(temp_path)
                pdf_path = os.path.join(self.pdf_output_dir, normalized_product, f"{shortcode}.pdf")

                if os.path.exists(pdf_path):
                    print(f"PDF already exists: {pdf_path}")
                    pdf_paths.append(pdf_path)
                    already_existed += 1
                    # Delete temp file
                    if os.path.exists(temp_path):
                        os.remove(temp_path)
                    continue

                # Process using moderator.py
                result = process_single_reel(temp_path, normalized_product, self.pdf_output_dir)

                if result:
                    if os.path.exists(pdf_path):
                        pdf_paths.append(pdf_path)
                        successful += 1
                    else:
                        failed += 1
                else:
                    failed += 1

                # Delete temp file
                if os.path.exists(temp_path):
                    os.remove(temp_path)

            # Cleanup temp directory
            if os.path.exists(temp_dir):
                shutil.rmtree(temp_dir)

            # Create appropriate message
            if already_existed > 0 and successful == 0:
                message = f"Processed {len(uploaded_files)} files. {already_existed} PDF(s) already existed."
            elif already_existed > 0:
                message = f"Processed {len(uploaded_files)} files. {successful} newly generated, {already_existed} already existed, {failed} failed."
            else:
                message = f"Processed {len(uploaded_files)} files. Success: {successful}, Failed: {failed}"

            return {
                "success": True,
                "pdf_paths": pdf_paths,
                "message": message
            }

        except Exception as e:
            return {
                "success": False,
                "pdf_paths": [],
                "message": f"Error processing uploaded files: {str(e)}"
            }

    def process_excel_file(self, excel_path, product="Excel"):
        """
        Process Excel file using pdf_insta.py to download reels, then process them.

        Args:
            excel_path: Path to Excel file
            product: Product name for folder organization

        Returns:
            dict: {"success": bool, "pdf_paths": list, "message": str}
        """
        try:
            print(f"\nProcessing Excel file: {excel_path}")

            # Note: For Excel files, the brand info is already in the Excel itself
            # So we don't need to normalize the product name here
            # The pdf_insta.py will handle brand/subbrand folder structure

            if not os.path.exists(excel_path):
                return {
                    "success": False,
                    "pdf_paths": [],
                    "message": f"Excel file not found: {excel_path}"
                }

            # Load Excel data with custom path
            df = load_creator_data(custom_excel_path=excel_path)

            # Download reels from Excel
            print("Downloading reels from Excel...")
            download_result = download_reels_from_df(df)

            print(f"Download summary: {download_result}")

            if download_result['successful'] == 0 and download_result['already_existed'] == 0:
                return {
                    "success": False,
                    "pdf_paths": [],
                    "message": "No reels were downloaded from Excel"
                }

            # Process downloaded reels
            downloaded_dir = "Downloaded Reels"
            if not os.path.exists(downloaded_dir):
                return {
                    "success": False,
                    "pdf_paths": [],
                    "message": "Downloaded Reels directory not found"
                }

            pdf_paths = []
            successful = 0
            failed = 0

            # Process each subfolder (brand/subbrand)
            for folder_name in os.listdir(downloaded_dir):
                folder_path = os.path.join(downloaded_dir, folder_name)
                if os.path.isdir(folder_path):
                    print(f"\nProcessing folder: {folder_name}")

                    mp4_files = [f for f in os.listdir(folder_path) if f.endswith('.mp4')]

                    for mp4_file in mp4_files:
                        video_path = os.path.join(folder_path, mp4_file)
                        print(f"Processing: {mp4_file}")

                        # Use folder_name as product (already normalized by pdf_insta.py)
                        result = process_single_reel(video_path, folder_name, self.pdf_output_dir)

                        if result:
                            shortcode = extract_shortcode(video_path)
                            pdf_path = os.path.join(self.pdf_output_dir, folder_name, f"{shortcode}.pdf")
                            if os.path.exists(pdf_path):
                                pdf_paths.append(pdf_path)
                                successful += 1
                            else:
                                failed += 1
                        else:
                            failed += 1

            return {
                "success": True,
                "pdf_paths": pdf_paths,
                "message": f"Downloaded {download_result['successful']} reels. Processed: {successful}, Failed: {failed}"
            }

        except Exception as e:
            return {
                "success": False,
                "pdf_paths": [],
                "message": f"Error processing Excel file: {str(e)}"
            }


# Convenience function for simple usage
def process_request(input_type, input_data, product="Default"):
    """
    Process a request based on input type.

    Args:
        input_type: "instagram_url", "local_folder", "uploaded_files", or "excel_file"
        input_data: URL, folder path, list of uploaded files, or Excel path
        product: Product name for folder organization

    Returns:
        dict: Result with success status and PDF paths
    """
    handler = BackendHandler()

    if input_type == "instagram_url":
        return handler.process_instagram_url(input_data, product)
    elif input_type == "local_folder":
        return handler.process_local_folder(input_data, product)
    elif input_type == "uploaded_files":
        return handler.process_uploaded_files(input_data, product)
    elif input_type == "excel_file":
        return handler.process_excel_file(input_data, product)
    else:
        return {
            "success": False,
            "pdf_paths": [],
            "message": f"Unknown input type: {input_type}"
        }
