import os
import re
import pandas as pd
import yt_dlp


# ============================================================
# CONFIGURATION
# ============================================================
# MASTER_DIR = os.getenv("MASTER_PATH_RECKITT")
# FILENAME = "Reckitt_Creator_Master.xlsx"
# print("MASTER_DIR =", MASTER_DIR)
# print("FILENAME =", FILENAME)
# EXCEL_PATH = os.path.join(MASTER_DIR, FILENAME)
MASTER_DIR = r"C:\Users\IT Analytics\Reckitt\Digital Reporting - Instagram_Collab_Intelligence\Master"
FILENAME = "Reckitt_Creator_Master.xlsx"
EXCEL_PATH = os.path.join(MASTER_DIR, FILENAME)

LINK_COLUMN = "Live Link"

OUTPUT_DIR = "Downloaded Reels"

# Filter for specific brands and sub-brands
# Note: DAL is a Brand in Excel but should be treated as Dettol sub-brand
BRAND_CONFIG = {
    "Lizol": ["LBC", "DFC"],
    "Dettol": ["WMC", "DKG", "DAL"],
    "Harpic": ["Flushmatic"],
    "DAL": ["DAL"]  # DAL brand (will be treated as Dettol sub-brand)
}

LIMIT_PER_SUBBRAND = None


def extract_shortcode(url):

    if not isinstance(url, str):
        return None

    url = url.strip()

    if not url:
        return None

    pattern = r"/(?:reel|reels|p)/([A-Za-z0-9_-]+)"

    match = re.search(pattern, url)

    if match:
        return match.group(1)

    return None


def load_creator_data(custom_excel_path=None):

    # Use custom path if provided, otherwise use default
    excel_path_to_use = custom_excel_path if custom_excel_path else EXCEL_PATH

    if not os.path.exists(excel_path_to_use):
        raise FileNotFoundError(
            f"Excel file not found:\n{excel_path_to_use}"
        )

    print("Reading Excel file...")

    df = pd.read_excel(excel_path_to_use)

    print(f"Total rows in Excel: {len(df)}")
    print("\nFirst 5 rows of data:")
    print(df.head())
    print("\nColumn names:")
    print(df.columns.tolist())

    # Debug: Show unique Brand values
    print("\nUnique Brand values:")
    print(df["Brand"].unique())

    # Debug: Show unique Sub_Brand values
    print("\nUnique Sub_Brand values:")
    print(df["Sub_Brand"].unique())

    # Check required columns
    required_columns = [
        "Brand",
        "Sub_Brand",
        LINK_COLUMN
    ]

    missing_columns = [
        col for col in required_columns
        if col not in df.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Missing columns in Excel: {missing_columns}"
        )

    # Filter for configured brands and sub-brands
    brand_filter = []
    sub_brand_filter = []

    for brand, sub_brands in BRAND_CONFIG.items():
        brand_filter.append(brand.lower())
        sub_brand_filter.extend([sb.lower() for sb in sub_brands])

    # Clean Sub_Brand by removing brand prefix only for Lizol (e.g., "Lizol_LBC" -> "LBC")
    df.loc[df["Brand"].str.lower() == "lizol", "Sub_Brand"] = df.loc[
        df["Brand"].str.lower() == "lizol", "Sub_Brand"
    ].astype(str).str.strip().str.replace(r'^[A-Za-z]+_', '', regex=True)

    df = df[
        (
            df["Brand"]
            .astype(str)
            .str.strip()
            .str.lower()
            .isin(brand_filter)
        )
        &
        (
            df["Sub_Brand"]
            .astype(str)
            .str.strip()
            .str.lower()
            .isin(sub_brand_filter)
        )
    ]

    print(f"\nProcessing configured brands: {list(BRAND_CONFIG.keys())}")
    print("\nBrand distribution:")
    print(df["Brand"].value_counts())
    print("\nSub_Brand distribution:")
    print(df["Sub_Brand"].value_counts())

    # Apply limit per sub-brand
    if LIMIT_PER_SUBBRAND is not None:
        df_list = []
        for sub_brand in sub_brand_filter:
            sub_df = df[df["Sub_Brand"].astype(str).str.strip().str.lower() == sub_brand]
            if len(sub_df) > 0:
                df_list.append(sub_df.head(LIMIT_PER_SUBBRAND))
        df = pd.concat(df_list, ignore_index=True)
        print(f"\nProcessing {LIMIT_PER_SUBBRAND} rows per sub-brand.")
        print(f"Total rows after limit: {len(df)}")

    return df


def download_reels_from_df(
    df,
    link_col=LINK_COLUMN,
    output_dir=OUTPUT_DIR
):

    # Check Brand column
    if "Brand" not in df.columns:
        raise ValueError(
            "Column 'Brand' not found in DataFrame."
        )

    # Check Sub_Brand column
    if "Sub_Brand" not in df.columns:
        raise ValueError(
            "Column 'Sub_Brand' not found in DataFrame."
        )

    # Check link column
    if link_col not in df.columns:
        raise ValueError(
            f"Column '{link_col}' not found in DataFrame."
        )

    # Remove blank links and keep Brand and Sub_Brand info
    df_filtered = df[
        df[link_col]
        .notna()
        &
        (df[link_col].astype(str).str.strip() != "")
    ].copy()

    # Clean link column
    df_filtered[link_col] = (
        df_filtered[link_col]
        .astype(str)
        .str.strip()
    )

    # Clean Brand column
    df_filtered["Brand"] = (
        df_filtered["Brand"]
        .astype(str)
        .str.strip()
    )

    # Clean Sub_Brand column
    df_filtered["Sub_Brand"] = (
        df_filtered["Sub_Brand"]
        .astype(str)
        .str.strip()
    )

    # Remove brand prefix from Sub_Brand only for Lizol (e.g., "Lizol_LBC" -> "LBC")
    df_filtered.loc[
        df_filtered["Brand"].str.lower() == "lizol", "Sub_Brand"
    ] = df_filtered.loc[
        df_filtered["Brand"].str.lower() == "lizol", "Sub_Brand"
    ].str.replace(r'^[A-Za-z]+_', '', regex=True)

    # Remove duplicate links
    df_filtered = df_filtered.drop_duplicates(subset=[link_col])

    total_links = len(df_filtered)

    # Create folders for all unique Brand/Sub_Brand combinations
    brand_subbrand_dirs = {}
    for _, row in df_filtered.iterrows():
        brand = row["Brand"]
        sub_brand = row["Sub_Brand"]

        # Treat DAL brand as Dettol sub-brand
        if brand.upper() == "DAL":
            brand = "Dettol"
            sub_brand = "DAL"

        # Use Brand_Sub_Brand format for Dettol and Harpic, just sub-brand for Lizol
        if brand.lower() == "lizol":
            dir_name = sub_brand
        else:
            dir_name = f"{brand}_{sub_brand}"

        dir_path = os.path.join(output_dir, dir_name)
        os.makedirs(dir_path, exist_ok=True)
        # Store with dir_name as key
        brand_subbrand_dirs[dir_name] = dir_path

    print("\n" + "=" * 60)
    print(f"Unique links found: {total_links}")
    print(f"Output folders created: {len(brand_subbrand_dirs)}")
    for dir_name, dir_path in brand_subbrand_dirs.items():
        print(f"  - {dir_name}: {dir_path}")
    print("=" * 60)

    # Counters
    successful = 0
    already_existed = 0
    failed = 0
    invalid_links = 0

    failed_urls = []


    for idx, row in df_filtered.iterrows():

        url = row[link_col]
        brand = row["Brand"]
        sub_brand = row["Sub_Brand"]

        print(f"\n[{idx}/{total_links}]")
        print(f"URL: {url}")
        print(f"Brand: {brand}")
        print(f"Sub_Brand: {sub_brand}")

        # Treat DAL brand as Dettol sub-brand
        if brand.upper() == "DAL":
            brand = "Dettol"
            sub_brand = "DAL"

        # Determine output folder based on Brand/Sub_Brand format
        if brand.lower() == "lizol":
            dir_name = sub_brand
        else:
            dir_name = f"{brand}_{sub_brand}"

        brand_output_dir = brand_subbrand_dirs.get(dir_name)
        if not brand_output_dir:
            print(f"Status: Unknown Brand/Sub_Brand combination, skipping...")
            invalid_links += 1
            continue

        # Extract shortcode
        shortcode = extract_shortcode(url)

        if not shortcode:

            print(
                "Status: Invalid Instagram Reel URL"
            )

            invalid_links += 1

            continue

        print(f"Shortcode: {shortcode}")

        # Output file path
        output_filepath = os.path.join(
            brand_output_dir,
            f"{shortcode}.mp4"
        )

        if os.path.exists(output_filepath):

            print(
                "Status: Already downloaded"
            )

            already_existed += 1

            continue



        ydl_opts = {
            "outtmpl": os.path.join(
                brand_output_dir,
                f"{shortcode}.%(ext)s"
            ),

            "format": "mp4/best",

            "quiet": True,

            "no_warnings": True,

            "overwrites": False,
        }

        # ====================================================
        # DOWNLOAD
        # ====================================================

        try:

            print("Status: Downloading...")

            with yt_dlp.YoutubeDL(ydl_opts) as ydl:

                ydl.download([url])

            # Check downloaded file
            if os.path.exists(output_filepath):

                successful += 1

                print("Status: SUCCESS")
                print(
                    f"Saved: {output_filepath}"
                )

            else:

                failed += 1
                failed_urls.append(url)

                print(
                    "Status: Download finished "
                    "but MP4 file was not found."
                )

        except Exception as e:

            failed += 1
            failed_urls.append(url)

            print("Status: FAILED")
            print(f"Error: {e}")

    # ========================================================
    # FINAL SUMMARY
    # ========================================================

    print("\n")
    print("=" * 60)
    print("DOWNLOAD SUMMARY")
    print("=" * 60)

    print(
        f"Total unique links : {total_links}"
    )

    print(
        f"Newly downloaded   : {successful}"
    )

    print(
        f"Already existed    : {already_existed}"
    )

    print(
        f"Invalid links      : {invalid_links}"
    )

    print(
        f"Failed downloads   : {failed}"
    )

    print("=" * 60)

    # ========================================================
    # FAILED URLS
    # ========================================================

    if failed_urls:

        print("\nFailed URLs:")

        for url in failed_urls:
            print(url)

    # Return result
    return {
        "total_links": total_links,
        "successful": successful,
        "already_existed": already_existed,
        "invalid_links": invalid_links,
        "failed": failed,
        "failed_urls": failed_urls
    }


# ============================================================
# MAIN PROGRAM
# ============================================================

if __name__ == "__main__":

    print("=" * 60)
    print("RECKITT BRANDS INSTAGRAM REEL DOWNLOADER")
    print("=" * 60)

    # Load Excel and filter data
    df = load_creator_data()

    print("\nDataFrame ready.")
    print(
        f"Rows to process: {len(df)}"
    )

    # Download reels
    result = download_reels_from_df(df)

    print("\nProcess completed.")
