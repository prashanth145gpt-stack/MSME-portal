from fastapi import FastAPI, UploadFile, File, Form
from fastapi.responses import JSONResponse
from pydantic import BaseModel
import os, time, json, boto3, subprocess
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.edge.service import Service as EdgeService
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.edge.options import Options
from selenium.webdriver.support.ui import WebDriverWait
from selenium.common.exceptions import TimeoutException, StaleElementReferenceException, NoSuchElementException
import urllib3, logging
from dotenv import load_dotenv
import oracledb
#apsscheduler lib
from apscheduler.schedulers.background import BackgroundScheduler
from datetime import datetime
import pytz

# timezone constant and scheduler instance.
IST = pytz.timezone("Asia/Kolkata")
scheduler = BackgroundScheduler(timezone=IST)


load_dotenv()

urllib3.disable_warnings()
logging.captureWarnings(True)

driv = r"C:\Users\nisg_prashanthv\Downloads\MSME\msedgedriver.exe"

AWS_ID = os.getenv("AWS_ACCESS_KEY_ID")
AWS_SEC = os.getenv("AWS_SECRET_ACCESS_KEY")
AWS_REG = os.getenv("AWS_REGION")
AWS_BUCKET = os.getenv("S3_BUCKET_NAME")

s3 = boto3.client(
    "s3",
    aws_access_key_id=AWS_ID,
    aws_secret_access_key=AWS_SEC,
    region_name=AWS_REG,
    verify=False
)

app = FastAPI()

oracledb.init_oracle_client(
    lib_dir=r"C:\Users\nisg_prashanthv\Downloads\MSME\instantclient_21_20"
)


def get_db():
    return oracledb.connect(
        user=os.getenv("ORACLE_USER"),
        password=os.getenv("ORACLE_PASS"),
        dsn=os.getenv("ORACLE_DSN")
    )

def get_verified_products():
    con = get_db()
    cur = con.cursor()

    cur.execute("""
        SELECT
          prod_id,
          'https://machineryportal.sidbi.in/product-item/' ||
          REPLACE(
            UTL_RAW.CAST_TO_VARCHAR2(
              UTL_ENCODE.BASE64_ENCODE(
                UTL_RAW.CAST_TO_RAW(prod_id)
              )
            ),
            CHR(10),''
          )
        FROM ms_product_master
        WHERE VERIFIED='Y'
    """)

    rows = cur.fetchall()
    cur.close()
    con.close()

    return [{"prod_id": r[0], "url": r[1]} for r in rows]



# absolute path for url.txt
#URL_FILE_PATH = r"C:\Users\nisg_prashanthv\Downloads\MSME\url.txt"

#schdeuler startup hook 
@app.on_event("startup")
def start_scheduler():
    scheduler.add_job(
        nightly_scheduler_job,
        trigger="cron",
        hour=15,
        minute=53,
        id="daily_1210_scheduler",
        replace_existing=True
    )

    scheduler.start()
    print("[SCHEDULER] Started – daily job scheduled at 12:10 AM IST")

# def get_db():
#     return oracledb.connect(user = ORACLE_USER, password = ORACLE_PASS,dsn =  ORACLE_DSN)

# def record_url_run(url, aws_path, retries, process_time):
#     con = get_db()
#     cur = con.cursor()
#     cur.execute("SELECT COUNT(1) FROM MSME_EXTRACTOR WHERE URL = :u", u=url)
#     exists = cur.fetchone()[0] > 0
#     cur.execute(
#         "INSERT INTO MSME_EXTRACTOR (URL, NEW_URL, AWS_PATH, SELENIUM_RETRIES, PROCESS_TIME) VALUES (:u, :n, :a, :r, :p)",
#         u=url,
#         n="N" if exists else "Y",
#         a=aws_path,
#         r=retries,
#         p=process_time
#     )
#     con.commit()
#     cur.close()
#     con.close()

def safe_filename(name):
    return name.strip().replace(" ", "_").replace("/", "_").replace("\\", "_").upper()

def create_driver():
    options = Options()
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--headless=new")
    service = EdgeService(driv)
    service.creation_flags = subprocess.CREATE_NO_WINDOW
    return webdriver.Edge(service=service, options=options)

def upload_text_to_s3(content, key):
    s3.put_object(
        Bucket=AWS_BUCKET,
        Key=f"metadata/{key}",
        Body=content.encode("utf-8"),
        ContentType="text/plain; charset=utf-8"
    )

# def upload_json_to_s3(data, key):
#     s3.put_object(
#         Bucket=AWS_BUCKET,
#         Key=f"metadata/{key}",
#         Body=json.dumps(data, ensure_ascii=False, indent=4).encode("utf-8"),
#         ContentType="application/json"
#     )


def upload_json_to_s3(data, key):
    s3.put_object(
        Bucket=AWS_BUCKET,
        Key=key,
        Body=json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"),
        ContentType="application/json"
    )

def is_already_scraped(prod_id):
    try:
        s3.head_object(
            Bucket=AWS_BUCKET,
            Key=f"metadata/{prod_id}.json"
        )
        return True
    except:
        return False

def save_metadata(prod_id, url, data):
    payload = {
        "prod_id": prod_id,
        "url": url,
        "data": data
    }
    upload_json_to_s3(payload, f"metadata/{prod_id}.json")   

def load_failures():
    try:
        obj = s3.get_object(Bucket=AWS_BUCKET, Key="metadata/failure.json")
        return json.loads(obj["Body"].read().decode("utf-8"))
    except:
        return []

def extract_all_verified_products():
    products = get_verified_products()
    report = {"processed": 0, "skipped": 0, "failed": 0}

    for item in products:
        prod_id = item["prod_id"]
        url = item["url"]

        if is_already_scraped(prod_id):
            report["skipped"] += 1
            continue

        try:
            data = extract_from_url(url)  # existing function
            save_metadata(prod_id, url, data)
            report["processed"] += 1

        except Exception as e:
            save_failure({
                "prod_id": prod_id,
                "url": url,
                "error": str(e),
                "time": str(datetime.now(IST))
            })
            report["failed"] += 1

    return report

def save_failure(entry):
    failures = load_failures()
    failures.append(entry)
    upload_json_to_s3(failures, "failure.json")

def save_metadata_to_s3(title, variant, url, info, details, tables):
    payload = {"Info": info, "url": url, "Details": details, **tables}
    base = f"{title}_{variant}"
    upload_json_to_s3(payload, f"{base}.metadata.json")
    txt = f"Info:\n{info}\n\nUrl: {url}\n\nDetails:\n{json.dumps(details, ensure_ascii=False, indent=2)}"
    upload_text_to_s3(txt, f"{base}.txt")
    return f"metadata/{base}.metadata.json"

# def scrape_urls(driver):

#     urls = []
#     wait = WebDriverWait(driver,20)

#     hmbtn = wait.until(
#         EC.element_to_be_clickable((By.CSS_SELECTOR,"div.mainHeading > button:first-of-type"))
#     )
#     hmbtn.click()

#     while True:

#         wait.until(
#             EC.presence_of_all_elements_located(
#                 (By.CSS_SELECTOR,"div.actionBtn > button:first-of-type")
#             )
#         )

#         time.sleep(1)

#         btncount = len(driver.find_elements(By.CSS_SELECTOR,"div.actionBtn > button:first-of-type"))

#         for i in range(btncount):

#             while True:
#                 try:

#                     curr_btns = driver.find_elements(By.CSS_SELECTOR,"div.actionBtn > button:first-of-type")
#                     btn = curr_btns[i]

#                     driver.execute_script("arguments[0].scrollIntoView({block:'center'});",btn)

#                     driver.execute_script("arguments[0].click();",btn)

#                     time.sleep(1)

#                     urls.append(driver.current_url)
#                     print(driver.current_url)

#                     driver.back()

#                     wait.until(
#                         EC.presence_of_all_elements_located(
#                             (By.CSS_SELECTOR,"div.actionBtn")
#                         )
#                     )

#                     time.sleep(1)

#                     break

#                 except StaleElementReferenceException:
#                     print("error1")
#                     time.sleep(1)
                    
#         try:

#             next_btn = driver.find_element(By.CSS_SELECTOR,'button[aria-label*="next"]')

#             if not next_btn.is_enabled():
#                 break

#             driver.execute_script("arguments[0].scrollIntoView();",next_btn)
#             driver.execute_script("arguments[0].click();",next_btn)

#             wait.until(
#                 EC.presence_of_all_elements_located(
#                     (By.CSS_SELECTOR,"div.actionBtn > button:first-of-type")
#                 )
#             )

#             time.sleep(2)

#         except NoSuchElementException:
#             print("error2")
#             break

#     driver.quit()

#     return urls

def extract_test_url(url):
    retry_count = 0
    start = time.time()
    aws_path = ""
    while retry_count < 3:
        driver = None
        try:
            driver = create_driver()
            driver.get(url)
            WebDriverWait(driver, 30).until(lambda d: d.execute_script("return document.readyState") == "complete")

            try:
                titles = WebDriverWait(driver, 20).until(
                    lambda d: d.find_element(By.CLASS_NAME, "mcnTlWpLft")
                )
                title_text = titles.find_element(By.TAG_NAME,'h1').text.strip()
            except:
                driver.refresh()
                WebDriverWait(driver, 20).until(lambda d: d.execute_script("return document.readyState") == "complete")
                titles = WebDriverWait(driver, 20).until(
                    lambda d: d.find_element(By.CLASS_NAME, "mcnTlWpLft")
                )
                title_text = titles.find_element(By.TAG_NAME,'h1').text.strip()

            title = safe_filename(title_text)

            try:
                variant_container = driver.find_element(By.CSS_SELECTOR, "div.MuiButtonGroup-root.MuiButtonGroup-contained.MuiButtonGroup-horizontal.MuiButtonGroup-colorPrimary")
                variant_buttons = variant_container.find_elements(By.TAG_NAME, "button")
            except:
                variant_buttons = [None]

            saved = []

            for idx, vb in enumerate(variant_buttons, 1):
                if vb:
                    try:
                        variant_name = vb.text.strip() or f"variant-{idx}"
                        driver.execute_script("arguments[0].click();", vb)
                        WebDriverWait(driver, 10).until(lambda d: d.execute_script("return document.readyState") == "complete")
                        time.sleep(0.8)
                    except:
                        variant_name = f"variant-{idx}"
                else:
                    variant_name = f"variant-{idx}"

                try:
                    info = driver.find_element(By.CLASS_NAME, "praGr").text.strip()
                except:
                    info = ""

                details = {}
                try:
                    lis = driver.find_elements(By.XPATH, "//div[contains(@class,'itmDtlstbl')]//ul/li")
                    for li in lis:
                        try:
                            k = li.find_element(By.TAG_NAME, "p").text.strip()
                            v = li.find_element(By.CLASS_NAME, "rslt").text.strip()
                            details[k] = v
                        except:
                            pass
                    # prcw = driver.find_element(By.CLASS_NAME,"prcRng").text.strip()
                    prcr = driver.find_element(By.CLASS_NAME,"ngtNmbr").text.strip()
                    details["Price Range"] = prcr
                except:
                    pass

                tables_json = {}
                tables = driver.find_elements(By.CLASS_NAME, "MuiTable-root")

                for t_idx, table in enumerate(tables, 1):
                    table_data = {}
                    try:
                        thead = table.find_element(By.TAG_NAME, "thead")
                        tbody = table.find_element(By.TAG_NAME, "tbody")
                        headers = [th.text.strip() for th in thead.find_elements(By.TAG_NAME, "th")]
                        rows = tbody.find_elements(By.TAG_NAME, "tr")

                        if t_idx == 1:
                            values = [td.text.strip() for td in tbody.find_elements(By.TAG_NAME, "td")]
                            for h, v in zip(headers, values):
                                table_data[h] = v
                        else:
                            row_headers = [r.find_elements(By.TAG_NAME, "td")[0].text.strip() for r in rows]
                            for col_idx, h in enumerate(headers[1:]):
                                table_data[h] = {}
                                for r_idx, r in enumerate(rows):
                                    table_data[h][row_headers[r_idx]] = r.find_elements(By.TAG_NAME, "td")[col_idx + 1].text.strip()
                    except:
                        pass

                    tables_json["Product Information" if t_idx == 1 else "Tech Specs"] = table_data

                # aws_path = save_metadata_to_s3(title, variant_name, url, info, details, tables_json)
                # saved.append(f"{title}_{variant_name}")

            print(f"Done: {url}")
            driver.quit()
            # record_url_run(url, aws_path, retry_count, round(time.time() - start, 2))
            return (title, variant_name, url, info, details, tables_json)

        except Exception as e:
            retry_count += 1
            try:
                if driver:
                    driver.quit()
            except:
                pass
            if retry_count >= 3:
                save_failure({"type": "url_failure", "url": url, "error": str(e)})
                # record_url_run(url, aws_path, retry_count, round(time.time() - start, 2))
                print(f"Failed: {url} : ",e)
            print(url, " : ", e)
            time.sleep(2)
    return []

def extract_from_url(url):
    retry_count = 0
    start = time.time()
    aws_path = ""
    while retry_count < 3:
        driver = None
        try:
            driver = create_driver()
            driver.get(url)
            WebDriverWait(driver, 30).until(lambda d: d.execute_script("return document.readyState") == "complete")

            try:
                titles = WebDriverWait(driver, 20).until(
                    lambda d: d.find_element(By.CLASS_NAME, "mcnTlWpLft")
                )
                title_text = titles.find_element(By.TAG_NAME,'h1').text.strip()
            except:
                driver.refresh()
                WebDriverWait(driver, 20).until(lambda d: d.execute_script("return document.readyState") == "complete")
                titles = WebDriverWait(driver, 20).until(
                    lambda d: d.find_element(By.CLASS_NAME, "mcnTlWpLft")
                )
                title_text = titles.find_element(By.TAG_NAME,'h1').text.strip()

            title = safe_filename(title_text)

            try:
                variant_container = driver.find_element(By.CSS_SELECTOR, "div.MuiButtonGroup-root.MuiButtonGroup-contained.MuiButtonGroup-horizontal.MuiButtonGroup-colorPrimary")
                variant_buttons = variant_container.find_elements(By.TAG_NAME, "button")
            except:
                variant_buttons = [None]

            saved = []

            for idx, vb in enumerate(variant_buttons, 1):
                if vb:
                    try:
                        variant_name = vb.text.strip() or f"variant-{idx}"
                        driver.execute_script("arguments[0].click();", vb)
                        WebDriverWait(driver, 10).until(lambda d: d.execute_script("return document.readyState") == "complete")
                        time.sleep(0.8)
                    except:
                        variant_name = f"variant-{idx}"
                else:
                    variant_name = f"variant-{idx}"

                try:
                    info = driver.find_element(By.CLASS_NAME, "praGr").text.strip()
                except:
                    info = ""

                details = {}
                try:
                    lis = driver.find_elements(By.XPATH, "//div[contains(@class,'itmDtlstbl')]//ul/li")
                    for li in lis:
                        try:
                            k = li.find_element(By.TAG_NAME, "p").text.strip()
                            v = li.find_element(By.CLASS_NAME, "rslt").text.strip()
                            details[k] = v
                        except:
                            pass
                    prcr = driver.find_element(By.CLASS_NAME,"ngtNmbr").text.strip()
                    details["Price Range"] = prcr
                except:
                    pass

                tables_json = {}
                tables = driver.find_elements(By.CLASS_NAME, "MuiTable-root")

                for t_idx, table in enumerate(tables, 1):
                    table_data = {}
                    try:
                        thead = table.find_element(By.TAG_NAME, "thead")
                        tbody = table.find_element(By.TAG_NAME, "tbody")
                        headers = [th.text.strip() for th in thead.find_elements(By.TAG_NAME, "th")]
                        rows = tbody.find_elements(By.TAG_NAME, "tr")

                        if t_idx == 1:
                            values = [td.text.strip() for td in tbody.find_elements(By.TAG_NAME, "td")]
                            for h, v in zip(headers, values):
                                table_data[h] = v
                        else:
                            row_headers = [r.find_elements(By.TAG_NAME, "td")[0].text.strip() for r in rows]
                            for col_idx, h in enumerate(headers[1:]):
                                table_data[h] = {}
                                for r_idx, r in enumerate(rows):
                                    table_data[h][row_headers[r_idx]] = r.find_elements(By.TAG_NAME, "td")[col_idx + 1].text.strip()
                    except:
                        pass

                    tables_json["Product Information" if t_idx == 1 else "Tech Specs"] = table_data

                aws_path = save_metadata_to_s3(title, variant_name, url, info, details, tables_json)
                saved.append(f"{title}_{variant_name}")

            print(f"Done: {url}")
            driver.quit()
            # record_url_run(url, aws_path, retry_count, round(time.time() - start, 2))
            return saved

        except Exception as e:
            retry_count += 1
            try:
                if driver:
                    driver.quit()
            except:
                pass
            if retry_count >= 3:
                save_failure({"type": "url_failure", "url": url, "error": str(e)})
                # record_url_run(url, aws_path, retry_count, round(time.time() - start, 2))
                print(f"Failed: {url} : ",e)
            print(url, " : ", e)
            time.sleep(2)
    return []

def scrape_sellers():
    retry_count = 0
    while retry_count < 3:
        driver = None
        try:
            driver = create_driver()
            driver.get("https://machineryportal.sidbi.in/home")
            WebDriverWait(driver, 40).until(lambda d: d.execute_script("return document.readyState") == "complete")

            seen = set()
            data = []
            start_time = time.time()

            while time.time() - start_time < 30:
                logos = driver.find_elements(By.CSS_SELECTOR, "div.logo-wrapper div.logo-track img.prtnr")
                if not logos:
                    break

                for l in logos:
                    try:
                        src = l.get_attribute("src")
                    except:
                        continue
                    if not src or src in seen:
                        continue

                    seen.add(src)

                    try:
                        driver.execute_script("arguments[0].click();", l)
                        WebDriverWait(driver, 20).until(
                            lambda d: d.find_element(By.CSS_SELECTOR, "div.cmp_nameVw > h4")
                        )

                        name = driver.find_element(By.CSS_SELECTOR, "div.cmp_nameVw > h4").text.strip()
                        try:
                            desc = driver.find_element(By.CSS_SELECTOR, "div.slrStr_cont > p").text.strip()
                        except:
                            desc = ""

                        if name:
                            data.append({
                                "Seller Name": name,
                                "Seller Url": driver.current_url,
                                "Seller Description": desc
                            })

                        driver.get("https://machineryportal.sidbi.in/home")
                        WebDriverWait(driver, 40).until(lambda d: d.execute_script("return document.readyState") == "complete")

                    except:
                        driver.get("https://machineryportal.sidbi.in/home")
                        WebDriverWait(driver, 40).until(lambda d: d.execute_script("return document.readyState") == "complete")

                try:
                    btn = driver.find_element(By.CSS_SELECTOR, "button.arrow.right")
                    driver.execute_script("arguments[0].click();", btn)
                    WebDriverWait(driver, 20).until(lambda d: d.execute_script("return document.readyState") == "complete")
                except:
                    break

            driver.quit()
            upload_json_to_s3(data, "sellers.json")
            return data

        except Exception as e:
            retry_count += 1
            print("sel_error: ",e)
            try:
                if driver:
                    driver.quit()
            except:
                pass
            if retry_count >= 3:
                save_failure({"type": "seller_failure", "error": str(e)})
            time.sleep(2)
            
    return []

def sel_check():
    while True:
        try:
            driver = create_driver()
            driver.get("https://machineryportal.sidbi.in/home")
            WebDriverWait(driver, 40).until(lambda d: d.execute_script("return document.readyState") == "complete")
            
            sells = driver.find_elements(By.CSS_SELECTOR,"div.nmbr")
            if sells:
                # print([sell.text.strip() for sell in sells])
                return int(sells[2].text.strip())
        
        except Exception as e:
            print("sel check: ",e)
            driver.refresh()
            WebDriverWait(driver, 40).until(lambda d: d.execute_script("return document.readyState") == "complete")
            
            sells = driver.find_elements(By.CSS_SELECTOR,"div.nmbr")
            if sells:
                # print([sell.text.strip() for sell in sells])
                return int(sells[2].text.strip())
                
            

# def extract_all():
#     driver = create_driver()
#     urls = scrape_urls(driver)
#     for i in urls:
#         extract_from_url(i)
#     scrape_sellers()
    
def get_sellers(func,x,retr = 10):
    for _ in range(retr):
        result = func()
        if len(result) == x:
            return result
    y = "Error - All sellers not obtained."
    return y

#url read 
def read_urls_from_file(file_path):
    if not os.path.exists(file_path):
        print(f"[URL FILE] File not found: {file_path}")
        return []

    
    with open(file_path, "rb") as f:
        print("[DEBUG RAW BYTES]", f.read(100))


    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        urls = [line.strip() for line in f if line.strip()]

    print(f"[URL FILE] Loaded {len(urls)} URLs from {file_path}")
    return urls

#scheduler 
def nightly_scheduler_job():
    print("[SCHEDULER] Job started at:", datetime.now(IST))
    result = extract_all_verified_products()
    print("[SCHEDULER] Job summary:", result)

# def nightly_scheduler_job():
#     """
#     Automated scheduler job – runs daily at 12:10 AM IST
#     """
#     print("[SCHEDULER] Job started at:", datetime.now(IST))

#     try:
#         urls = read_urls_from_file(URL_FILE_PATH)

#         for url in urls:
#             extract_from_url(url)

#         scrape_sellers()

#         print("[SCHEDULER] Job completed successfully")

#     except Exception as e:
#         print("[SCHEDULER] Job failed:", e)
                 

class UrlModel(BaseModel):
    url: str

@app.post("/extract_single_test")
async def extract_single(payload: str = Form(...)): 
    files = extract_test_url(str(payload))
    data = scrape_sellers()
    print(data)
    return files

@app.post("/extract_bulk")
async def extract_bulk(file: UploadFile = File(...)):
    content = await file.read()
    urls = [l.strip() for l in content.decode("utf-8", errors="ignore").splitlines() if l.strip()]
    results = []
    for url in urls:
        results += extract_from_url(url)
    data = scrape_sellers()
    # x = sel_check()
    # while x != len(data): 
    #     data = scrape_sellers()
    # else:
    return JSONResponse({"status": "done", "count": len(results)})

@app.post("/sellers")
async def extract_sellers(query : str):
    if query.lower().strip() == "yes":
        # data = scrape_sellers()
        x = sel_check()
        print(x)
        data = get_sellers(scrape_sellers,x)
        upload_json_to_s3(data,"sellers.json")
        return JSONResponse({"status":"done"})

@app.post("/ping")
def ping():
    return {"ok" : True}

@app.post("/trigger/manual")
def manual_trigger(application_url: str):
    """
    Manual trigger for new application ID
    """
    try:
        result = extract_from_url(application_url)
        return {
            "status": "success",
            "application_url": application_url,
            "results": len(result)
        }
    except Exception as e:
        return {
            "status": "failed",
            "error": str(e)
        }