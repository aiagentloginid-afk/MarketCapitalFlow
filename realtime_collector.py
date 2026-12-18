
import os
import json
import asyncio
import requests
import websockets
import time

from dotenv import load_dotenv


# =========================================================
# 기본 설정
# =========================================================

load_dotenv()

APP_KEY = os.getenv("KIWOOM_APP_KEY")
SECRET_KEY = os.getenv("KIWOOM_SECRET_KEY")

BASE_URL = "https://api.kiwoom.com"
SOCKET_URL = "wss://api.kiwoom.com:10000/api/websocket"

TOP100_REFRESH_INTERVAL = 60

# 테마 구성 캐시 갱신: 24시간
THEME_REFRESH_INTERVAL = 24 * 60 * 60

# 테마 조회 실패 시 재시도: 5분
THEME_RETRY_INTERVAL = 300

THEME_CACHE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "infostock_theme_cache.json"
)

SOR_SUFFIX = "_AL"

# 시장 코드
MARKET_CODES = {
    "001": "코스피",
    "101": "코스닥"
}

EXCLUDED_KEYWORDS = [
    "KODEX", "TIGER", "ACE", "RISE", "SOL",
    "HANARO", "KOSEF", "레버리지", "인버스",
    "선물", "ETN"
]


# =========================================================
# 종목코드 처리
# =========================================================

def normalize_stock_code(stock_code):

    if not stock_code:
        return ""

    code = str(stock_code).strip()

    if "_" in code:
        code = code.split("_")[0]

    return code


def make_sor_stock_code(stock_code):

    if not stock_code:
        return ""

    code = str(stock_code).strip()

    if code.endswith("_AL"):
        return code

    if code.endswith("_NX"):
        code = normalize_stock_code(code)

    return f"{code}{SOR_SUFFIX}"


def is_excluded_stock(stock_name):

    stock_name = str(stock_name or "")

    return any(
        keyword in stock_name
        for keyword in EXCLUDED_KEYWORDS
    )


def safe_number(value, default=0.0):

    if value is None:
        return default

    try:
        value = str(value).strip()
        value = value.replace(",", "")
        value = value.replace("%", "")
        value = value.replace("+", "")

        if not value or value == "-":
            return default

        if value.startswith("--"):
            value = "-" + value[2:]

        return float(value)

    except (ValueError, TypeError):
        return default


def prepare_stock(stock):

    result = dict(stock)

    result["stk_cd"] = normalize_stock_code(
        result.get("stk_cd")
    )

    # REST 거래대금: 백만원 → 원
    result["trde_prica"] = (
        safe_number(result.get("trde_prica"))
        * 1_000_000
    )

    return result


# =========================================================
# 공통 API
# =========================================================

def get_access_token():

    if not APP_KEY or not SECRET_KEY:
        raise Exception(
            "KIWOOM_APP_KEY 또는 KIWOOM_SECRET_KEY가 .env에 없습니다."
        )

    response = requests.post(
        BASE_URL + "/oauth2/token",
        headers={
            "Content-Type": "application/json;charset=UTF-8"
        },
        json={
            "grant_type": "client_credentials",
            "appkey": APP_KEY,
            "secretkey": SECRET_KEY
        },
        timeout=15
    )

    data = response.json()

    if response.status_code != 200 or not data.get("token"):
        raise Exception(f"토큰 발급 실패: {data}")

    print("키움 API 인증 성공!")

    return data["token"]


def make_api_headers(token, api_id, cont_yn="N", next_key=""):

    return {
        "Content-Type": "application/json;charset=UTF-8",
        "authorization": f"Bearer {token}",
        "api-id": api_id,
        "cont-yn": cont_yn,
        "next-key": next_key
    }


# =========================================================
# 거래대금 TOP 30
# =========================================================

def get_top_trading_value_stocks(token=None):

    if token is None:
        token = get_access_token()

    response = requests.post(
        BASE_URL + "/api/dostk/rkinfo",
        headers=make_api_headers(token, "ka10032"),
        json={
            "mrkt_tp": "000",
            "mang_stk_incls": "0",
            "stex_tp": "3"
        },
        timeout=15
    )

    data = response.json()

    if response.status_code != 200 or data.get("return_code", 0) != 0:
        raise Exception(
            f"거래대금 TOP 30 조회 실패: {data}"
        )

    stocks = data.get("trde_prica_upper", [])

    filtered_stocks = []

    for stock in stocks:

        if is_excluded_stock(stock.get("stk_nm", "")):
            continue

        prepared = prepare_stock(stock)

        if not prepared["stk_cd"]:
            continue

        filtered_stocks.append(prepared)

    top_stocks = filtered_stocks[:30]

    print(
        "거래대금 TOP 30 조회 완료:",
        len(top_stocks),
        "종목"
    )

    return top_stocks


# =========================================================
# 거래대금 TOP 100
# =========================================================

def get_top_100_trading_value_stocks(token=None):

    if token is None:
        token = get_access_token()

    url = BASE_URL + "/api/dostk/rkinfo"

    stocks = []
    seen_codes = set()

    cont_yn = "N"
    next_key = ""

    page = 0
    max_pages = 10

    while len(stocks) < 100 and page < max_pages:

        response = requests.post(
            url,
            headers=make_api_headers(
                token,
                "ka10032",
                cont_yn,
                next_key
            ),
            json={
                "mrkt_tp": "000",
                "mang_stk_incls": "0",
                "stex_tp": "3"
            },
            timeout=15
        )

        data = response.json()

        if response.status_code != 200 or data.get("return_code", 0) != 0:
            raise Exception(
                f"거래대금 TOP 100 조회 실패: {data}"
            )

        page += 1

        for stock in data.get("trde_prica_upper", []):

            if is_excluded_stock(stock.get("stk_nm", "")):
                continue

            prepared = prepare_stock(stock)
            stock_code = prepared["stk_cd"]

            if not stock_code or stock_code in seen_codes:
                continue

            seen_codes.add(stock_code)
            stocks.append(prepared)

            if len(stocks) >= 100:
                break

        cont_yn = response.headers.get("cont-yn", "N")
        next_key = response.headers.get("next-key", "")

        if cont_yn != "Y":
            break

        if len(stocks) < 100:
            time.sleep(0.2)

    print(
        "거래대금 TOP 100 조회 완료:",
        len(stocks),
        "종목"
    )

    return stocks


# =========================================================
# 인포스탁 테마 목록 조회 ka10106
# =========================================================

def get_infostock_theme_list(token=None):

    if token is None:
        token = get_access_token()

    response = requests.post(
        BASE_URL + "/api/dostk/thme",
        headers=make_api_headers(token, "ka10106"),
        json={},
        timeout=15
    )

    data = response.json()

    if response.status_code != 200 or data.get("return_code", 0) != 0:
        raise Exception(
            f"인포스탁 테마 목록 조회 실패: {data}"
        )

    return data.get("list") or []


# =========================================================
# 인포스탁 테마별 구성 종목 조회 ka10107
# =========================================================

def get_infostock_theme_stocks(theme_code, token=None):

    if token is None:
        token = get_access_token()

    response = requests.post(
        BASE_URL + "/api/dostk/thme",
        headers=make_api_headers(token, "ka10107"),
        json={
            "code": str(theme_code)
        },
        timeout=15
    )

    data = response.json()

    if response.status_code != 200 or data.get("return_code", 0) != 0:
        raise Exception(
            f"테마 구성 종목 조회 실패 ({theme_code}): {data}"
        )

    return data.get("list") or []


# =========================================================
# 전체 인포스탁 테마 구성 종목 수집
# =========================================================

def load_infostock_theme_mapping(token=None):

    if token is None:
        token = get_access_token()

    theme_list = get_infostock_theme_list(token)

    theme_mapping = []
    failed_themes = []

    total = len(theme_list)

    print("인포스탁 테마 수집 시작:", total)

    if total == 0:
        raise Exception(
            "인포스탁 테마 목록이 비어 있습니다."
        )

    for index, theme in enumerate(theme_list, start=1):

        theme_code = str(theme.get("code", ""))
        theme_name = theme.get("name", "")

        if not theme_code:
            continue

        try:

            stock_list = get_infostock_theme_stocks(
                theme_code,
                token
            )

            stock_codes = sorted({
                normalize_stock_code(stock.get("stk_cd"))
                for stock in stock_list
                if stock.get("stk_cd")
            })

            theme_mapping.append({
                "code": theme_code,
                "name": theme_name,
                "stock_codes": stock_codes
            })

        except Exception as error:

            failed_themes.append({
                "code": theme_code,
                "name": theme_name,
                "error": str(error)
            })

            print(
                "테마 조회 실패:",
                theme_name,
                error
            )

        if index < total:
            time.sleep(0.22)

    print(
        "테마 수집 결과:",
        len(theme_mapping),
        "개 성공 /",
        len(failed_themes),
        "개 실패"
    )

    return {
        "themes": theme_mapping,
        "failed_themes": failed_themes
    }


# =========================================================
# 테마 캐시 불러오기
# =========================================================

def load_theme_cache():

    if not os.path.exists(THEME_CACHE_FILE):
        return None

    try:

        with open(
            THEME_CACHE_FILE,
            "r",
            encoding="utf-8"
        ) as file:

            data = json.load(file)

        themes = data.get("themes", [])

        if not isinstance(themes, list) or not themes:
            return None

        valid_themes = []

        for theme in themes:

            if not isinstance(theme, dict):
                continue

            if not theme.get("code"):
                continue

            stock_codes = theme.get("stock_codes", [])

            if not isinstance(stock_codes, list):
                continue

            valid_themes.append({
                "code": str(theme["code"]),
                "name": str(theme.get("name", "")),
                "stock_codes": sorted({
                    normalize_stock_code(code)
                    for code in stock_codes
                    if normalize_stock_code(code)
                })
            })

        if not valid_themes:
            return None

        return valid_themes

    except (OSError, ValueError, TypeError):

        print("인포스탁 테마 캐시를 읽을 수 없습니다.")

        return None


# =========================================================
# 테마 캐시 저장
# =========================================================

def save_theme_cache(themes):

    temp_file = THEME_CACHE_FILE + ".tmp"

    try:

        data = {
            "saved_at": datetime_now_string(),
            "themes": themes
        }

        with open(
            temp_file,
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                data,
                file,
                ensure_ascii=False
            )

        os.replace(
            temp_file,
            THEME_CACHE_FILE
        )

        return True

    except (OSError, TypeError, ValueError) as error:

        print("테마 캐시 저장 실패:", error)

        if os.path.exists(temp_file):

            try:
                os.remove(temp_file)
            except OSError:
                pass

        return False


def datetime_now_string():

    from datetime import datetime

    return datetime.now().strftime("%Y%m%d%H%M%S")


# =========================================================
# 인포스탁 테마 캐시 자동 관리
# =========================================================

async def refresh_theme_mapping_loop(
    on_theme_mapping=None,
    token=None
):

    print("인포스탁 테마 캐시 관리 시작!")

    cached_themes = await asyncio.to_thread(
        load_theme_cache
    )

    cache_exists = cached_themes is not None

    if cache_exists:

        if on_theme_mapping is not None:
            on_theme_mapping(cached_themes)

        cache_age = (
            time.time()
            - os.path.getmtime(THEME_CACHE_FILE)
        )

        print(
            "인포스탁 테마 캐시 로드 완료:",
            len(cached_themes),
            "개"
        )

    else:

        cache_age = THEME_REFRESH_INTERVAL

        print("인포스탁 테마 캐시가 없습니다. 최초 조회를 시작합니다.")

    if cache_exists and cache_age < THEME_REFRESH_INTERVAL:

        wait_seconds = (
            THEME_REFRESH_INTERVAL - cache_age
        )

        await asyncio.sleep(wait_seconds)

    while True:

        try:

            result = await asyncio.to_thread(
                load_infostock_theme_mapping,
                token
            )

            themes = result["themes"]
            failed_themes = result["failed_themes"]

            if not themes:
                raise Exception(
                    "조회된 테마 데이터가 없습니다."
                )

            if not failed_themes:

                saved = await asyncio.to_thread(
                    save_theme_cache,
                    themes
                )

                if on_theme_mapping is not None:
                    on_theme_mapping(themes)

                cache_exists = True

                print(
                    "인포스탁 테마 전체 갱신 완료:",
                    len(themes),
                    "개"
                )

                if not saved:
                    print("캐시는 기존 파일을 유지합니다.")

                await asyncio.sleep(
                    THEME_REFRESH_INTERVAL
                )

                continue

            print(
                "테마 일부 조회 실패:",
                len(failed_themes),
                "개. 기존 데이터 유지"
            )

            if not cache_exists and themes:

                if on_theme_mapping is not None:
                    on_theme_mapping(themes)

            await asyncio.sleep(
                THEME_RETRY_INTERVAL
            )

        except asyncio.CancelledError:
            raise

        except Exception as error:

            print(
                "인포스탁 테마 갱신 오류:",
                error
            )

            await asyncio.sleep(
                THEME_RETRY_INTERVAL
            )


# =========================================================
# WebSocket 연결
# =========================================================

async def connect_websocket(token=None):

    if token is None:
        token = get_access_token()

    print("키움 WebSocket 서버 연결 중...")

    ws = await websockets.connect(
        SOCKET_URL,
        ping_interval=None,
        open_timeout=15
    )

    await ws.send(json.dumps({
        "trnm": "LOGIN",
        "token": token
    }))

    response = json.loads(await ws.recv())

    if response.get("return_code") != 0:

        await ws.close()

        raise Exception(
            f"WebSocket 로그인 실패: {response}"
        )

    print("WebSocket 로그인 성공!")

    return ws


# =========================================================
# 실시간 종목 등록
# =========================================================

async def register_stocks(
    ws,
    stock_codes,
    refresh="1"
):

    if not stock_codes:
        return

    sor_codes = list(dict.fromkeys(
        make_sor_stock_code(code)
        for code in stock_codes
        if code
    ))

    if not sor_codes:
        return

    await ws.send(json.dumps({
        "trnm": "REG",
        "grp_no": "1",
        "refresh": refresh,
        "data": [
            {
                "item": sor_codes,
                "type": ["0B"]
            }
        ]
    }))

    print(
        "SOR 실시간 등록 요청:",
        len(sor_codes),
        "종목"
    )


# =========================================================
# 시장 지수 및 시장 현황 실시간 등록
# =========================================================

async def register_market_data(
    ws,
    refresh="0"
):

    market_codes = list(MARKET_CODES.keys())

    await ws.send(json.dumps({
        "trnm": "REG",
        "grp_no": "1",
        "refresh": refresh,
        "data": [
            {
                "item": market_codes,
                "type": ["0J", "0U"]
            }
        ]
    }))

    print(
        "시장 실시간 등록 요청:",
        "코스피 / 코스닥",
        "(0J 지수, 0U 종목 현황)"
    )


# =========================================================
# 실시간 등록 해제
# =========================================================

async def remove_stocks(ws, stock_codes):

    if not stock_codes:
        return

    sor_codes = list(dict.fromkeys(
        make_sor_stock_code(code)
        for code in stock_codes
        if code
    ))

    if not sor_codes:
        return

    await ws.send(json.dumps({
        "trnm": "REMOVE",
        "grp_no": "1",
        "refresh": "1",
        "data": [
            {
                "item": sor_codes,
                "type": ["0B"]
            }
        ]
    }))

    print(
        "실시간 등록 해제 요청:",
        len(sor_codes),
        "종목"
    )


# =========================================================
# TOP 100 종목 변동 비교
# =========================================================

def compare_top100_stock_lists(
    old_stocks,
    new_stocks
):

    old_codes = {
        normalize_stock_code(stock.get("stk_cd"))
        for stock in old_stocks
    }

    new_codes = {
        normalize_stock_code(stock.get("stk_cd"))
        for stock in new_stocks
    }

    removed_codes = sorted(old_codes - new_codes)
    added_codes = sorted(new_codes - old_codes)

    return added_codes, removed_codes


# =========================================================
# TOP 100 60초 자동 갱신
# =========================================================

async def refresh_top100_loop(
    ws,
    initial_stocks,
    on_top100=None,
    token=None
):

    current_stocks = initial_stocks

    while True:

        await asyncio.sleep(
            TOP100_REFRESH_INTERVAL
        )

        try:

            new_stocks = await asyncio.to_thread(
                get_top_100_trading_value_stocks,
                token
            )

            added_codes, removed_codes = (
                compare_top100_stock_lists(
                    current_stocks,
                    new_stocks
                )
            )

            await remove_stocks(
                ws,
                removed_codes
            )

            await register_stocks(
                ws,
                added_codes,
                refresh="1"
            )

            current_stocks = new_stocks

            if on_top100 is not None:
                on_top100(current_stocks)

            print(
                "TOP 100 갱신 완료:",
                len(current_stocks),
                "종목 / 신규:",
                len(added_codes),
                "/ 이탈:",
                len(removed_codes)
            )

        except Exception as error:

            print(
                "TOP 100 갱신 오류:",
                error
            )

            print(
                "기존 종목 목록과 실시간 등록은 유지합니다."
            )


# =========================================================
# 시장 실시간 데이터 변환
# =========================================================

def prepare_market_data(item):

    real_type = item.get("type")
    market_code = str(item.get("item", ""))

    values = item.get("values", {})

    market_name = MARKET_CODES.get(
        market_code,
        market_code
    )

    market_data = {
        "market_code": market_code,
        "market_name": market_name,
        "data_type": real_type,
        "time": values.get("20")
    }

    # 0J: 업종지수
    if real_type == "0J":

        market_data.update({
            "index": safe_number(values.get("10")),
            "change": safe_number(values.get("11")),
            "change_rate": safe_number(values.get("12"))
        })

    # 0U: 업종등락
    elif real_type == "0U":

        cumulative_value_million = safe_number(
            values.get("14")
        )

        market_data.update({
            "advancing_count": int(
                safe_number(values.get("252"))
            ),
            "upper_limit_count": int(
                safe_number(values.get("251"))
            ),
            "unchanged_count": int(
                safe_number(values.get("253"))
            ),
            "declining_count": int(
                safe_number(values.get("255"))
            ),
            "lower_limit_count": int(
                safe_number(values.get("254"))
            ),
            "cumulative_trading_value": (
                cumulative_value_million * 1_000_000
            )
        })

    else:
        return None

    return market_data


# =========================================================
# 실시간 체결 및 시장 데이터 수신
# =========================================================

async def receive_stock_data(
    ws,
    on_tick=None,
    on_market_data=None
):

    print("실시간 체결 및 시장 데이터 수신 시작!")

    while True:

        message = await ws.recv()
        data = json.loads(message)

        if data.get("trnm") == "PING":

            await ws.send(json.dumps(data))
            continue

        if data.get("trnm") == "REAL":

            for item in data.get("data", []):

                real_type = item.get("type")

                # -----------------------------------------
                # 시장 데이터: 0J / 0U
                # -----------------------------------------

                if real_type in ("0J", "0U"):

                    market_data = prepare_market_data(item)

                    if (
                        market_data is not None
                        and on_market_data is not None
                    ):
                        on_market_data(market_data)

                    continue

                # -----------------------------------------
                # 주식 체결 데이터: 0B
                # -----------------------------------------

                if real_type != "0B":
                    continue

                raw_stock_code = item.get("item")
                values = item.get("values", {})

                stock_code = normalize_stock_code(
                    raw_stock_code
                )

                if not stock_code:
                    continue

                cumulative_value_million = safe_number(
                    values.get("14")
                )

                cumulative_value_won = (
                    cumulative_value_million * 1_000_000
                )

                stock_data = {
                    "stock_code": stock_code,
                    "subscription_code": raw_stock_code,
                    "exchange_code": values.get("9081"),
                    "time": values.get("20"),
                    "price": values.get("10"),
                    "change": values.get("11"),
                    "change_rate": values.get("12"),
                    "volume": values.get("15"),
                    "cumulative_trading_value": cumulative_value_won
                }

                if on_tick is not None:
                    on_tick(stock_data)

        else:

            if data.get("return_code") not in (None, 0):
                print("키움 WebSocket 응답:", data)


# =========================================================
# 전체 데이터 수집 실행
# =========================================================

async def run_collector(
    on_tick=None,
    on_stocks=None,
    on_top100=None,
    on_theme_mapping=None,
    on_market_data=None
):

    token = get_access_token()

    ws = await connect_websocket(token)

    refresh_task = None
    theme_task = None

    try:

        # 1. 거래대금 TOP 30 조회
        top_stocks = await asyncio.to_thread(
            get_top_trading_value_stocks,
            token
        )

        if on_stocks is not None:
            on_stocks(top_stocks)

        # 2. 테마 분석용 TOP 100 조회
        top100_stocks = await asyncio.to_thread(
            get_top_100_trading_value_stocks,
            token
        )

        if on_top100 is not None:
            on_top100(top100_stocks)

        # 3. TOP 100 SOR 실시간 등록
        stock_codes = [
            stock["stk_cd"]
            for stock in top100_stocks
        ]

        await register_stocks(
            ws,
            stock_codes,
            refresh="0"
        )

        # 4. 코스피 / 코스닥 시장 실시간 등록
        # 기존 TOP 100 구독을 유지하기 위해 refresh=0
        await register_market_data(
            ws,
            refresh="0"
        )

        # 5. TOP 100 60초 자동 갱신
        refresh_task = asyncio.create_task(
            refresh_top100_loop(
                ws,
                top100_stocks,
                on_top100=on_top100,
                token=token
            )
        )

        # 6. 인포스탁 테마 캐시 관리
        theme_task = asyncio.create_task(
            refresh_theme_mapping_loop(
                on_theme_mapping=on_theme_mapping,
                token=token
            )
        )

        # 7. 실시간 체결 및 시장 데이터 수신
        await receive_stock_data(
            ws,
            on_tick=on_tick,
            on_market_data=on_market_data
        )

    finally:

        if refresh_task is not None:

            refresh_task.cancel()

            try:
                await refresh_task
            except asyncio.CancelledError:
                pass

        if theme_task is not None:

            theme_task.cancel()

            try:
                await theme_task
            except asyncio.CancelledError:
                pass

        await ws.close()

        print("WebSocket 연결 종료!")


# =========================================================
# 단독 실행
# =========================================================

async def main():

    await run_collector()


if __name__ == "__main__":

    try:

        asyncio.run(main())

    except KeyboardInterrupt:

        print("사용자가 프로그램을 종료했습니다.")

    except Exception as error:

        print("오류 발생:", error)
