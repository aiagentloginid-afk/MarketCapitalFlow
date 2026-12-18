
import os
import time
import requests
from dotenv import load_dotenv

# 1. 인증정보 불러오기
load_dotenv()

APP_KEY = os.getenv("KIWOOM_APP_KEY")
SECRET_KEY = os.getenv("KIWOOM_SECRET_KEY")

BASE_URL = "https://api.kiwoom.com"


# 2. 액세스 토큰 발급
def get_access_token():

    url = BASE_URL + "/oauth2/token"

    headers = {
        "Content-Type": "application/json;charset=UTF-8"
    }

    body = {
        "grant_type": "client_credentials",
        "appkey": APP_KEY,
        "secretkey": SECRET_KEY
    }

    response = requests.post(
        url,
        headers=headers,
        json=body,
        timeout=15
    )

    data = response.json()

    if response.status_code != 200 or not data.get("token"):
        raise Exception(f"토큰 발급 실패: {data}")

    return data["token"]


# 3. 거래대금 상위 종목 조회
def get_top30(token):

    url = BASE_URL + "/api/dostk/rkinfo"

    stocks = []

    cont_yn = "N"
    next_key = ""

    for page in range(10):

        headers = {
            "Content-Type": "application/json;charset=UTF-8",
            "authorization": f"Bearer {token}",
            "api-id": "ka10032",
            "cont-yn": cont_yn,
            "next-key": next_key
        }

        body = {
            "mrkt_tp": "000",
            "mang_stk_incls": "0",
            "stex_tp": "3"
        }

        response = requests.post(
            url,
            headers=headers,
            json=body,
            timeout=15
        )

        if response.status_code != 200:
            raise Exception(f"조회 실패: {response.text}")

        data = response.json()

        if data.get("return_code") not in (None, 0, "0"):
            raise Exception(f"API 오류: {data}")

        page_stocks = data.get("trde_prica_upper", [])

        if not isinstance(page_stocks, list):
            raise Exception(f"예상하지 못한 응답: {data}")

        stocks.extend(page_stocks)

        print(f"{page + 1}페이지 수집: {len(page_stocks)}개")

        # 30개 수집 완료
        if len(stocks) >= 30:
            break

        # 다음 페이지 존재 여부 확인
        cont_yn = response.headers.get("cont-yn", "N")
        next_key = response.headers.get("next-key", "")

        if cont_yn != "Y":
            break

        time.sleep(0.2)

    return stocks[:30]


# 4. 프로그램 실행
if __name__ == "__main__":

    print("키움증권 연결 중...")

    token = get_access_token()

    print("인증 성공!")
    print("거래대금 상위 종목 조회 중...")

    stocks = get_top30(token)

    print("\n===== 거래대금 상위 종목 =====")

    for stock in stocks:

        print(
            f"{stock.get('now_rank')}위 | "
            f"{stock.get('stk_nm')} | "
            f"현재가: {stock.get('cur_prc')} | "
            f"등락률: {stock.get('flu_rt')}% | "
            f"거래대금: {stock.get('trde_prica')}"
        )

    print(f"\n총 {len(stocks)}개 종목 수집 완료")
