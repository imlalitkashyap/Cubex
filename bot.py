import os
import sys
import requests
import json
import re
import html
import time
import random
import base64
import urllib.parse
from urllib.parse import urlparse

# ==========================================
# 💎 SPIDYUNIVERSE PRO MATRIX CONFIGURATION 💎
# ==========================================
AUTH_TOKEN = os.environ.get("AUTH_TOKEN", "").strip()
GITHUB_TOKEN = os.environ.get("GH_PAT", "").strip()

GITHUB_USERNAME = "imlalitkashyap"  # APNA USERNAME YAHAN DAAL LENA
GITHUB_REPO = "Tests"
GITHUB_FOLDER = "data"

TEST_SERIES_LINK = os.environ.get("SERIES_LINK", "").strip()

# Har file mein sirf 25 tests, taaki file size limit ke andar rahe
CHUNK_SIZE = 25
# ==========================================


class TokenExpired(Exception):
    pass


class MatrixExtractor:
    def __init__(self, auth_token):
        self.auth_token = auth_token
        self.headers = {
            "authorization": f"Bearer {self.auth_token}",
            "x-tb-client": "web,1.2",
            "user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        }
        self.consec_401 = 0  # lagataar kitne 401 aaye

    def fetch(self, url, params=None, method='GET', json_data=None):
        last = ""
        for _ in range(3):
            try:
                time.sleep(0.8)
                if method == 'GET':
                    resp = requests.get(url, headers=self.headers, params=params, timeout=30)
                else:
                    resp = requests.post(url, headers=self.headers, params=params, json=json_data, timeout=30)

                if resp.status_code == 401:
                    self.consec_401 += 1
                    print(f"⚠️ Testbook HTTP 401 for {url} | reply: {resp.text[:200]}")
                    if self.consec_401 >= 8:
                        raise TokenExpired("Lagataar 8 baar 401 aaya")
                    return None
                if resp.status_code in [400, 403, 404]:
                    print(f"⚠️ Testbook HTTP {resp.status_code} for {url} | reply: {resp.text[:200]}")
                    return None

                body = resp.json()
                if body.get('success'):
                    self.consec_401 = 0
                    return body
                last = f"success=false: {str(body)[:200]}"
            except TokenExpired:
                raise
            except Exception as e:
                last = f"error: {e}"
                time.sleep(3)
        print(f"⚠️ Fetch fail ({last}) for {url}")
        return None

    def get_slug(self, url):
        path = urlparse(url).path.strip('/').split('/')
        if 'test-series' in path:
            return path[path.index('test-series') - 1]
        return path[-1]

    def submit(self, tid):
        self.fetch(f"https://api-new.testbook.com/api/v2/tests/{tid}", params={"auth_code": self.auth_token, "language": "English", "attemptNo": 1}, method='POST', json_data={"task": "submit"})

    def clean(self, txt):
        if isinstance(txt, dict):
            txt = txt.get('text', txt.get('value', ''))
        txt = str(txt or "")
        match = re.search(r"'value':\s*'([^']*)'", txt)
        if match:
            txt = match.group(1)
        return re.sub(r'src="//', 'src="https://', html.unescape(txt))

    def build_json(self, t_en, a_en, t_hn, a_hn):
        q_data, a_data = t_en['data'], a_en['data']
        q_hn, a_hn = t_hn.get('data', q_data), a_hn.get('data', a_data)
        quiz = {"test_id": q_data['_id'], "title": {"en": q_data.get('title', ''), "hn": q_hn.get('title', '')}, "total_questions": 0, "sections": []}
        for sec_e, sec_h in zip(q_data.get('sections', []), q_hn.get('sections', [])):
            s = {"section_id": sec_e['_id'], "title": {"en": sec_e.get('title', ''), "hn": sec_h.get('title', '')}, "questions": []}
            for qe, qh in zip(sec_e.get('questions', []), sec_h.get('questions', [])):
                qid = qe['_id']
                ae, ah = a_data.get(qid, {}), a_hn.get(qid, {})
                s['questions'].append({
                    "question_id": qid,
                    "content": {"en": self.clean(qe.get('en', {}).get('value', '')), "hn": self.clean(qh.get('hn', {}).get('value', ''))},
                    "options": {"en": [self.clean(o) for o in qe.get('en', {}).get('options', [])], "hn": [self.clean(o) for o in qh.get('hn', {}).get('options', [])]},
                    "correct_answer": ae.get('correctOption', ''),
                    "solution": {"en": {"text": self.clean(ae.get('sol', {}).get('en', {}).get('value', ''))}, "hn": {"text": self.clean(ah.get('sol', {}).get('hn', {}).get('value', ''))}}
                })
            quiz['sections'].append(s)
            quiz['total_questions'] += len(s['questions'])
        return quiz


def gh_headers():
    return {"Authorization": f"token {GITHUB_TOKEN}", "Accept": "application/vnd.github.v3+json"}


def check_github_access():
    """Extraction shuru karne se pehle hi check: token valid hai aur repo mein write access hai?"""
    url = f"https://api.github.com/repos/{GITHUB_USERNAME}/{GITHUB_REPO}"
    try:
        r = requests.get(url, headers=gh_headers(), timeout=30)
    except Exception as e:
        print(f"❌ GitHub se connect nahi ho paya: {e}")
        return False

    if r.status_code == 200:
        perms = r.json().get('permissions') or {}
        if perms.get('push') is False:
            print(f"❌ GH_PAT ko '{GITHUB_USERNAME}/{GITHUB_REPO}' mein WRITE access nahi hai. Token mein Contents: Read and write do.")
            return False
        print(f"✅ GitHub access OK: {GITHUB_USERNAME}/{GITHUB_REPO}")
        return True
    if r.status_code == 401:
        print("❌ GH_PAT invalid ya expire ho chuka hai (401 Bad credentials). Naya token banao aur secret update karo.")
    elif r.status_code == 404:
        print(f"❌ Repo '{GITHUB_USERNAME}/{GITHUB_REPO}' nahi mila (404). Ya to naam/username galat hai, ya GH_PAT ko is repo ka access nahi diya gaya.")
    else:
        print(f"❌ GitHub check failed: HTTP {r.status_code} {r.text[:300]}")
    return False


def upload_with_retry(folder_name, filename, content):
    path = f"{GITHUB_FOLDER}/{folder_name}/{filename}"
    url = f"https://api.github.com/repos/{GITHUB_USERNAME}/{GITHUB_REPO}/contents/{urllib.parse.quote(path)}"
    headers = gh_headers()
    encoded = base64.b64encode(json.dumps(content, ensure_ascii=False, indent=2).encode('utf-8')).decode('utf-8')
    last_err = "unknown"

    for attempt in range(1, 9):
        try:
            sha_resp = requests.get(url, headers=headers, timeout=30)
            sha = sha_resp.json().get('sha') if sha_resp.status_code == 200 else None

            data = {"message": f"Added {filename} to {folder_name}", "content": encoded}
            if sha:
                data["sha"] = sha

            res = requests.put(url, headers=headers, json=data, timeout=120)

            if res.status_code in [200, 201]:
                return True, ""

            last_err = f"HTTP {res.status_code}: {res.text[:300]}"
            print(f"⚠️ Upload attempt {attempt}/8 failed -> {last_err}")

            if res.status_code in [401, 404, 422]:
                # Token ya repo ka problem hai, retry se theek nahi hoga
                return False, last_err
            # 409 (conflict), 403/429 (rate limit): random wait ke baad dobara
            wait = int(res.headers.get("Retry-After", 0)) or (3 + random.randint(0, 7) * attempt)
            time.sleep(min(wait, 60))
        except Exception as e:
            last_err = f"Exception: {e}"
            print(f"⚠️ Upload attempt {attempt}/8 error -> {last_err}")
            time.sleep(3)
    return False, f"Max retries reached. Last error: {last_err}"


def run():
    if not AUTH_TOKEN or not GITHUB_TOKEN:
        print("❌ CRITICAL ERROR: Auth Token ya GitHub PAT Secrets mein missing hai!")
        sys.exit(1)

    if not TEST_SERIES_LINK:
        print("❌ SERIES_LINK empty hai.")
        sys.exit(1)

    if not check_github_access():
        sys.exit(1)

    ext = MatrixExtractor(AUTH_TOKEN)
    slug = ext.get_slug(TEST_SERIES_LINK)
    details = ext.fetch(f"https://api.testbook.com/api/v1/test-series/slug?url={slug}&language=English")

    if not details:
        print(f"❌ Series details nahi mili (AUTH_TOKEN expire ho sakta hai ya link galat hai): {TEST_SERIES_LINK}")
        sys.exit(1)
    details = details['data']['details']
    print(f"🚀 Started: {details['name']}")

    tids = []
    for sec in details.get('sections', []):
        for sub in (sec.get('subsections', []) or [{'id': ""}]):
            res = ext.fetch(f"https://api.testbook.com/api/v2/test-series/{details['id']}/tests/details?testType=all&sectionId={sec['id']}&subSectionId={sub.get('id', '')}&skip=0&limit=9999&language=English")
            if res:
                for t in res['data']['tests']:
                    tid = t.get('testId', t.get('id'))
                    if tid and tid not in tids:
                        tids.append(tid)

    total_tests = len(tids)
    print(f"🎯 Total Tests: {total_tests}")
    if total_tests == 0:
        print("⚠️ Is series mein koi test nahi mila.")
        sys.exit(1)

    master = {"series_id": details['id'], "series_name": details['name'], "tests": []}
    state = {"part": 1, "failed_uploads": 0, "saved_parts": 0}
    extracted_total = 0
    skipped = 0

    clean_series_name = re.sub(r'[^a-zA-Z0-9 ]', '', details['name']).strip()
    folder_name = f"✅ {clean_series_name}"
    base_filename = clean_series_name.replace(' ', '_')

    def flush():
        if not master["tests"]:
            return
        master["total_tests"] = len(master["tests"])
        filename = f"{base_filename}_Part_{state['part']}.json"
        print(f"🚀 Uploading {filename} to '{folder_name}'...")
        success, err_msg = upload_with_retry(folder_name, filename, master)
        if success:
            print(f"✅ SAVED: {folder_name}/{filename}")
            state["saved_parts"] += 1
        else:
            print(f"❌ UPLOAD FAILED: {err_msg}")
            state["failed_uploads"] += 1
        master["tests"] = []
        state["part"] += 1

    token_dead = False
    try:
        for i, tid in enumerate(tids, 1):
            q_en = ext.fetch(f"https://api-new.testbook.com/api/v2/tests/{tid}", params={"auth_code": AUTH_TOKEN, "language": "English"})
            if not q_en:
                print(f"⏭️ Skip {tid}: question paper nahi mila")
                skipped += 1
            else:
                q_hn = ext.fetch(f"https://api-new.testbook.com/api/v2/tests/{tid}", params={"auth_code": AUTH_TOKEN, "language": "Hindi"})

                ext.submit(tid)
                time.sleep(0.8)

                a_en = ext.fetch(f"https://api-new.testbook.com/api/v2/tests/{tid}/answers", params={"auth_code": AUTH_TOKEN, "language": "English"})
                if not a_en:
                    print(f"⏭️ Skip {tid}: answers nahi mile")
                    skipped += 1
                else:
                    a_hn = ext.fetch(f"https://api-new.testbook.com/api/v2/tests/{tid}/answers", params={"auth_code": AUTH_TOKEN, "language": "Hindi"})
                    try:
                        quiz = ext.build_json(q_en, a_en, q_hn or q_en, a_hn or a_en)
                    except Exception as e:
                        print(f"⏭️ Skip {tid}: build error {e}")
                        quiz = None
                        skipped += 1
                    if quiz and quiz['total_questions'] > 0:
                        master["tests"].append(quiz)
                        extracted_total += 1
                    elif quiz:
                        print(f"⏭️ Skip {tid}: 0 questions")
                        skipped += 1

            if i % 10 == 0:
                print(f"🔄 {details['name']}: {i}/{total_tests} fetched... (ok={extracted_total}, skipped={skipped})")

            # Chunk poora hote hi turant upload
            if len(master["tests"]) >= CHUNK_SIZE:
                flush()

            time.sleep(0.3)
    except TokenExpired as e:
        token_dead = True
        print(f"🛑 STOP: {e}. Token expire/invalid lag raha hai, baaki tests chhod rahe hain.")

    # Loop khatam hone ke baad bacha hua last chunk bhi upload karo
    flush()

    print(f"\n🎉 TOTAL COMPLETED: {extracted_total}/{total_tests} tests! (skipped={skipped}, parts saved={state['saved_parts']}, upload failures={state['failed_uploads']})")

    # Job tabhi green ho jab sach mein kuch save hua ho
    if token_dead:
        print("❌ Token beech mein fail hua, extraction adhura hai.")
        sys.exit(1)
    if state["failed_uploads"] > 0 or state["saved_parts"] == 0:
        print("❌ Kuch bhi save nahi hua ya uploads fail hue. Upar ke logs dekho.")
        sys.exit(1)


if __name__ == "__main__":
    run()
