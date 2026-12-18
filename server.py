
from datetime import datetime, timedelta
import asyncio
import json
import os
import base64
import hashlib
import hmac
import time

from contextlib import asynccontextmanager, suppress

from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Request
from fastapi.responses import JSONResponse

from realtime_collector import run_collector, normalize_stock_code


# =========================================================
# 환경변수 및 인증 설정
# =========================================================

load_dotenv()

AUTH_USERNAME = os.getenv("AUTH_USERNAME", "")
AUTH_SECRET_KEY = os.getenv("AUTH_SECRET_KEY", "")
AUTH_PASSWORD_HASH = os.getenv("AUTH_PASSWORD_HASH", "")

AUTH_COOKIE_NAME = "mcf_session"
AUTH_SESSION_MAX_AGE = 7 * 24 * 60 * 60


# =========================================================
# 인증 보안 함수
# =========================================================

def base64url_encode(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def base64url_decode(data):
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def verify_password(password):
    try:
        algorithm, iterations, salt, expected_hash = (
            AUTH_PASSWORD_HASH.split("$")
        )

        if algorithm != "pbkdf2_sha256":
            return False

        iterations = int(iterations)

        if iterations <= 0 or iterations > 2_000_000:
            return False

        salt_bytes = base64url_decode(salt)
        expected_bytes = base64url_decode(expected_hash)

        actual_hash = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt_bytes,
            iterations
        )

        return hmac.compare_digest(
            actual_hash,
            expected_bytes
        )

    except (ValueError, TypeError):
        return False


def create_session_token(username):
    expires_at = int(time.time()) + AUTH_SESSION_MAX_AGE

    payload = f"{username}|{expires_at}".encode("utf-8")

    encoded_payload = base64url_encode(payload)

    signature = hmac.new(
        AUTH_SECRET_KEY.encode("utf-8"),
        encoded_payload.encode("utf-8"),
        hashlib.sha256
    ).digest()

    return (
        encoded_payload
        + "."
        + base64url_encode(signature)
    )


def verify_session_token(token):
    if not token or not AUTH_SECRET_KEY:
        return False

    try:
        encoded_payload, encoded_signature = token.split(".")

        expected_signature = hmac.new(
            AUTH_SECRET_KEY.encode("utf-8"),
            encoded_payload.encode("utf-8"),
            hashlib.sha256
        ).digest()

        supplied_signature = base64url_decode(
            encoded_signature
        )

        if not hmac.compare_digest(
            expected_signature,
            supplied_signature
        ):
            return False

        payload = base64url_decode(
            encoded_payload
        ).decode("utf-8")

        username, expires_at = payload.rsplit("|", 1)

        if username != AUTH_USERNAME:
            return False

        if int(expires_at) < int(time.time()):
            return False

        return True

    except (ValueError, TypeError, UnicodeDecodeError):
        return False


def is_secure_request(request):
    forwarded_proto = request.headers.get(
        "x-forwarded-proto", ""
    ).split(",")[0].strip().lower()

    if forwarded_proto == "https":
        return True

    cf_visitor = request.headers.get("cf-visitor", "")

    return '"scheme":"https"' in cf_visitor.replace(" ", "")


def is_secure_websocket(websocket):
    forwarded_proto = websocket.headers.get(
        "x-forwarded-proto", ""
    ).split(",")[0].strip().lower()

    if forwarded_proto == "https":
        return True

    cf_visitor = websocket.headers.get("cf-visitor", "")

    return '"scheme":"https"' in cf_visitor.replace(" ", "")


def get_authenticated_user(request):
    token = request.cookies.get(AUTH_COOKIE_NAME)

    if verify_session_token(token):
        return AUTH_USERNAME

    return None

# =========================================================
# 저장 파일
# =========================================================

STATE_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "minute_ranking_state.json"
)

MINUTE_FINALIZE_DELAY = 5


# =========================================================
# 전역 데이터
# =========================================================

active_connections = set()

latest_ticks = {}

top_stocks = []
top100_stocks = []

theme_mapping = []
theme_results = []

# 모든 테마의 계산 결과
all_theme_results = {}

# 종목코드별 소속 테마 인덱스
stock_theme_index = {}


# =========================================================
# 시장 요약 데이터
# =========================================================

# 코스피 / 코스닥 실시간 데이터 저장
market_data_by_code = {
    "001": {
        "market_name": "코스피",
        "index": None,
        "breadth": None
    },
    "101": {
        "market_name": "코스닥",
        "index": None,
        "breadth": None
    }
}


# =========================================================
# 1분 거래대금 분석 데이터
# =========================================================

minute_data = {}

previous_minute_data = {}

minute_top_up = []
minute_top_down = []

previous_minute_top_up_codes = set()
previous_minute_top_down_codes = set()

last_finalized_minute = None


# =========================================================
# 브라우저 전송 작업 관리
# =========================================================

pending_tick_broadcasts = {}

tick_broadcast_task = None

theme_broadcast_task = None

market_broadcast_task = None


# =========================================================
# 종목코드 처리
# =========================================================

def get_stock_code(stock_code):

    return normalize_stock_code(stock_code)


# =========================================================
# 숫자 변환
# =========================================================

def safe_float(value):

    try:

        if value is None:
            return 0.0

        value = (
            str(value)
            .replace(",", "")
            .replace("%", "")
            .strip()
        )

        if not value or value == "-":
            return 0.0

        return float(value)

    except (ValueError, TypeError):

        return 0.0


# =========================================================
# 체결 시각 변환
# =========================================================

def get_minute_key(trade_time):

    digits = "".join(
        char for char in str(trade_time)
        if char.isdigit()
    )

    if len(digits) >= 14:

        timestamp = digits[-14:]

        return (
            timestamp[:12],
            timestamp[-6:]
        )

    if len(digits) >= 6:

        clock = digits[-6:]

        today = datetime.now().strftime("%Y%m%d")

        return (
            today + clock[:4],
            clock
        )

    return None, None


# =========================================================
# 마지막 확정 순위 저장
# =========================================================

def save_minute_state():

    state = {
        "saved_at": datetime.now().strftime(
            "%Y%m%d%H%M%S"
        ),
        "last_finalized_minute": last_finalized_minute,
        "minute_top_up": minute_top_up,
        "minute_top_down": minute_top_down,
        "previous_minute_data": previous_minute_data,
        "previous_minute_top_up_codes": list(
            previous_minute_top_up_codes
        ),
        "previous_minute_top_down_codes": list(
            previous_minute_top_down_codes
        )
    }

    temp_file = STATE_FILE + ".tmp"

    try:

        with open(
            temp_file,
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                state,
                file,
                ensure_ascii=False
            )

        os.replace(
            temp_file,
            STATE_FILE
        )

    except (OSError, TypeError, ValueError):

        with suppress(OSError):
            if os.path.exists(temp_file):
                os.remove(temp_file)


# =========================================================
# 마지막 확정 순위 복원
# =========================================================

def load_minute_state():

    global minute_top_up
    global minute_top_down
    global previous_minute_data
    global previous_minute_top_up_codes
    global previous_minute_top_down_codes
    global last_finalized_minute

    if not os.path.exists(STATE_FILE):
        return

    try:

        with open(
            STATE_FILE,
            "r",
            encoding="utf-8"
        ) as file:

            state = json.load(file)

        minute_top_up = state.get(
            "minute_top_up",
            []
        )

        minute_top_down = state.get(
            "minute_top_down",
            []
        )

        saved_minute = state.get(
            "last_finalized_minute"
        )

        today = datetime.now().strftime("%Y%m%d")

        if (
            saved_minute
            and saved_minute[:8] == today
        ):

            last_finalized_minute = saved_minute

            previous_minute_data = state.get(
                "previous_minute_data",
                {}
            )

            previous_minute_top_up_codes = set(
                state.get(
                    "previous_minute_top_up_codes",
                    []
                )
            )

            previous_minute_top_down_codes = set(
                state.get(
                    "previous_minute_top_down_codes",
                    []
                )
            )

        else:

            last_finalized_minute = None

            previous_minute_data = {}

            previous_minute_top_up_codes = set()

            previous_minute_top_down_codes = set()

            minute_top_up = []
            minute_top_down = []

    except (OSError, ValueError, TypeError):

        minute_top_up = []
        minute_top_down = []

        previous_minute_data = {}

        previous_minute_top_up_codes = set()
        previous_minute_top_down_codes = set()

        last_finalized_minute = None


load_minute_state()


# =========================================================
# 시장 요약 데이터 생성
# =========================================================


def get_market_summary():

    kospi = market_data_by_code["001"]
    kosdaq = market_data_by_code["101"]

    kospi_index = kospi["index"] or {}
    kosdaq_index = kosdaq["index"] or {}

    kospi_breadth = kospi["breadth"] or {}
    kosdaq_breadth = kosdaq["breadth"] or {}

    # 코스피 + 코스닥 전체 종목 수 합산
    advancing_count = (
        safe_float(kospi_breadth.get("advancing_count"))
        + safe_float(kosdaq_breadth.get("advancing_count"))
    )

    unchanged_count = (
        safe_float(kospi_breadth.get("unchanged_count"))
        + safe_float(kosdaq_breadth.get("unchanged_count"))
    )

    declining_count = (
        safe_float(kospi_breadth.get("declining_count"))
        + safe_float(kosdaq_breadth.get("declining_count"))
    )

    # 시장별 전체 거래대금
    kospi_trading_value = safe_float(
        kospi_breadth.get("cumulative_trading_value")
    )

    kosdaq_trading_value = safe_float(
        kosdaq_breadth.get("cumulative_trading_value")
    )

    return {
        "kospi": {
            "market_name": "코스피",

            "index": {
                "index": kospi_index.get("index"),
                "change": kospi_index.get("change"),
                "change_rate": kospi_index.get("change_rate")
            },

            "breadth": {
                "advancing_count": int(
                    safe_float(kospi_breadth.get("advancing_count"))
                ),
                "unchanged_count": int(
                    safe_float(kospi_breadth.get("unchanged_count"))
                ),
                "declining_count": int(
                    safe_float(kospi_breadth.get("declining_count"))
                ),
                "cumulative_trading_value": kospi_trading_value
            }
        },

        "kosdaq": {
            "market_name": "코스닥",

            "index": {
                "index": kosdaq_index.get("index"),
                "change": kosdaq_index.get("change"),
                "change_rate": kosdaq_index.get("change_rate")
            },

            "breadth": {
                "advancing_count": int(
                    safe_float(kosdaq_breadth.get("advancing_count"))
                ),
                "unchanged_count": int(
                    safe_float(kosdaq_breadth.get("unchanged_count"))
                ),
                "declining_count": int(
                    safe_float(kosdaq_breadth.get("declining_count"))
                ),
                "cumulative_trading_value": kosdaq_trading_value
            }
        },

        "market_totals": {
            "advancing_count": int(advancing_count),
            "unchanged_count": int(unchanged_count),
            "declining_count": int(declining_count),

            "cumulative_trading_value": (
                kospi_trading_value + kosdaq_trading_value
            )
        }
    }



# =========================================================
# 시장 요약 데이터 수신
# =========================================================

def handle_market_data(market_data):

    market_code = str(
        market_data.get("market_code", "")
    )

    data_type = market_data.get("data_type")

    if market_code not in market_data_by_code:
        return

    market = market_data_by_code[market_code]

    # 0J: 업종지수
    if data_type == "0J":

        market["index"] = {
            "index": safe_float(
                market_data.get("index")
            ),
            "change": safe_float(
                market_data.get("change")
            ),
            "change_rate": safe_float(
                market_data.get("change_rate")
            ),
            "time": market_data.get("time")
        }

    # 0U: 업종등락
    elif data_type == "0U":

        market["breadth"] = {
            "advancing_count": int(
                safe_float(
                    market_data.get("advancing_count")
                )
            ),
            "unchanged_count": int(
                safe_float(
                    market_data.get("unchanged_count")
                )
            ),
            "declining_count": int(
                safe_float(
                    market_data.get("declining_count")
                )
            ),
            "upper_limit_count": int(
                safe_float(
                    market_data.get("upper_limit_count")
                )
            ),
            "lower_limit_count": int(
                safe_float(
                    market_data.get("lower_limit_count")
                )
            ),
            "cumulative_trading_value": safe_float(
                market_data.get("cumulative_trading_value")
            ),
            "time": market_data.get("time")
        }


    else:

        return

    print(

        f"[시장 데이터] "

        f"시장={market_code} "

        f"유형={data_type} "

        f"데이터={market}"

    )

    schedule_market_broadcast()


# =========================================================
# 1분 거래대금 누적
# =========================================================

def update_minute_data(stock_data):

    global last_finalized_minute

    stock_code = get_stock_code(
        stock_data.get("stock_code")
    )

    if not stock_code:
        return

    minute_key, trade_order = get_minute_key(
        stock_data.get("time", "")
    )

    if not minute_key:
        return

    if (
        last_finalized_minute is not None
        and minute_key <= last_finalized_minute
    ):
        return

    price = abs(
        safe_float(stock_data.get("price"))
    )

    volume = abs(
        safe_float(stock_data.get("volume"))
    )

    if price <= 0 or volume <= 0:
        return

    minute_bucket = minute_data.setdefault(
        minute_key,
        {}
    )

    if stock_code not in minute_bucket:

        minute_bucket[stock_code] = {
            "minute": minute_key,
            "open": price,
            "close": price,
            "trading_value": 0,
            "first_time": trade_order,
            "last_time": trade_order
        }

    current = minute_bucket[stock_code]

    if trade_order < current["first_time"]:

        current["first_time"] = trade_order
        current["open"] = price

    if trade_order >= current["last_time"]:

        current["last_time"] = trade_order
        current["close"] = price

    current["trading_value"] += price * volume


# =========================================================
# 종목명 매핑
# =========================================================

def get_stock_name_map():

    stock_name_map = {}

    for stock in top100_stocks + top_stocks:

        code = get_stock_code(
            stock.get("stk_cd")
        )

        if code:

            stock_name_map[code] = stock.get(
                "stk_nm",
                ""
            )

    return stock_name_map


# =========================================================
# 1분 거래대금 상승 / 하락 TOP 10 계산
# =========================================================

def calculate_minute_rankings(completed_data):

    global minute_top_up
    global minute_top_down

    stock_name_map = get_stock_name_map()

    up_stocks = []
    down_stocks = []

    for stock_code, stock in completed_data.items():

        open_price = stock["open"]
        close_price = stock["close"]
        trading_value = stock["trading_value"]

        if open_price <= 0:
            continue

        if trading_value < 2_000_000_000:
            continue

        change_rate = (
            (close_price - open_price)
            / open_price
        ) * 100

        previous_stock = previous_minute_data.get(
            stock_code
        )

        previous_value = (
            previous_stock["trading_value"]
            if previous_stock
            else 0
        )

        if previous_value > 0:

            trading_value_change_rate = round(
                (
                    trading_value - previous_value
                ) / previous_value * 100,
                2
            )

        else:

            trading_value_change_rate = "신규"

        result = {
            "stock_code": stock_code,
            "stock_name": stock_name_map.get(
                stock_code,
                ""
            ),
            "trading_value": round(trading_value),
            "change_rate": round(change_rate, 2),
            "previous_trading_value": round(previous_value),
            "trading_value_change_rate": trading_value_change_rate
        }

        if close_price > open_price:
            up_stocks.append(result)

        elif close_price < open_price:
            down_stocks.append(result)

    up_stocks.sort(
        key=lambda x: x["trading_value"],
        reverse=True
    )

    down_stocks.sort(
        key=lambda x: x["trading_value"],
        reverse=True
    )

    minute_top_up = up_stocks[:10]
    minute_top_down = down_stocks[:10]

    for rank, stock in enumerate(
        minute_top_up,
        start=1
    ):

        stock["rank"] = rank

        stock["is_new"] = (
            stock["stock_code"]
            not in previous_minute_top_up_codes
        )

    for rank, stock in enumerate(
        minute_top_down,
        start=1
    ):

        stock["rank"] = rank

        stock["is_new"] = (
            stock["stock_code"]
            not in previous_minute_top_down_codes
        )


# =========================================================
# 1분 마감 처리
# =========================================================

async def finalize_minute_data(minute_key):

    global previous_minute_data
    global previous_minute_top_up_codes
    global previous_minute_top_down_codes
    global last_finalized_minute

    if (
        last_finalized_minute is not None
        and minute_key <= last_finalized_minute
    ):
        return

    completed_data = minute_data.pop(
        minute_key,
        {}
    )

    if not completed_data:
        return

    calculate_minute_rankings(
        completed_data
    )

    previous_minute_data = completed_data

    previous_minute_top_up_codes = {
        stock["stock_code"]
        for stock in minute_top_up
    }

    previous_minute_top_down_codes = {
        stock["stock_code"]
        for stock in minute_top_down
    }

    last_finalized_minute = minute_key

    save_minute_state()

    await broadcast_minute_rankings()

    for old_key in list(minute_data):

        if old_key <= minute_key:
            minute_data.pop(old_key, None)


# =========================================================
# 1분 스케줄러
# =========================================================

async def minute_scheduler():

    while True:

        await asyncio.sleep(0.5)

        now = datetime.now()

        safe_time = now - timedelta(
            seconds=MINUTE_FINALIZE_DELAY
        )

        cutoff_minute_key = safe_time.strftime(
            "%Y%m%d%H%M"
        )

        completed_minutes = sorted(
            minute_key
            for minute_key in minute_data
            if minute_key < cutoff_minute_key
        )

        for minute_key in completed_minutes:

            await finalize_minute_data(
                minute_key
            )


# =========================================================
# 브라우저 전송 공통
# =========================================================

async def broadcast_message(message):

    disconnected = []

    for connection in list(active_connections):

        try:

            await connection.send_json(message)

        except Exception:

            disconnected.append(connection)

    for connection in disconnected:

        active_connections.discard(connection)


# =========================================================
# 실시간 체결 전송 작업
# =========================================================

async def tick_broadcast_worker():

    global pending_tick_broadcasts
    global tick_broadcast_task

    try:

        while pending_tick_broadcasts:

            pending = pending_tick_broadcasts
            pending_tick_broadcasts = {}

            for stock_data in pending.values():

                await broadcast_message(stock_data)

    finally:

        tick_broadcast_task = None

        if pending_tick_broadcasts:

            tick_broadcast_task = asyncio.create_task(
                tick_broadcast_worker()
            )


def schedule_tick_broadcast(stock_data):

    global tick_broadcast_task

    stock_code = stock_data["stock_code"]

    pending_tick_broadcasts[stock_code] = stock_data

    if (
        tick_broadcast_task is None
        or tick_broadcast_task.done()
    ):

        tick_broadcast_task = asyncio.create_task(
            tick_broadcast_worker()
        )


# =========================================================
# TOP 100 브라우저 전송
# =========================================================

async def broadcast_top100(stocks):

    await broadcast_message({
        "type": "top100_update",
        "top100_stocks": stocks
    })


# =========================================================
# 1분 순위 브라우저 전송
# =========================================================

async def broadcast_minute_rankings():

    await broadcast_message({
        "type": "minute_ranking_update",
        "minute_top_up": minute_top_up,
        "minute_top_down": minute_top_down
    })


# =========================================================
# 시장 요약 브라우저 전송
# =========================================================

async def broadcast_market_summary():

    await broadcast_message({
        "type": "market_summary_update",
        "market_summary": get_market_summary()
    })


async def market_broadcast_worker():

    global market_broadcast_task

    await asyncio.sleep(0)

    await broadcast_market_summary()

    market_broadcast_task = None


def schedule_market_broadcast():

    global market_broadcast_task

    if (
        market_broadcast_task is None
        or market_broadcast_task.done()
    ):

        market_broadcast_task = asyncio.create_task(
            market_broadcast_worker()
        )


# =========================================================
# 테마 브라우저 전송
# =========================================================

async def broadcast_themes():

    await broadcast_message({
        "type": "theme_update",
        "themes": theme_results
    })


async def theme_broadcast_worker():

    global theme_broadcast_task

    await asyncio.sleep(0)

    await broadcast_themes()


def schedule_theme_broadcast():

    global theme_broadcast_task

    if (
        theme_broadcast_task is None
        or theme_broadcast_task.done()
    ):

        theme_broadcast_task = asyncio.create_task(
            theme_broadcast_worker()
        )


# =========================================================
# TOP100 종목 맵
# =========================================================

def get_top100_map():

    return {
        get_stock_code(stock.get("stk_cd")): stock
        for stock in top100_stocks
        if stock.get("stk_cd")
    }


# =========================================================
# 개별 테마 계산
# =========================================================

def calculate_single_theme(theme):

    top100_map = get_top100_map()

    theme_stocks = []

    for raw_stock_code in theme.get(
        "stock_codes",
        []
    ):

        stock_code = get_stock_code(
            raw_stock_code
        )

        stock = top100_map.get(stock_code)

        if stock is None:
            continue

        tick = latest_ticks.get(stock_code)

        if tick is not None:

            change_rate = safe_float(
                tick.get("change_rate")
            )

            price = tick.get("price")

            trading_value = tick.get(
                "cumulative_trading_value"
            )

        else:

            change_rate = safe_float(
                stock.get("flu_rt")
            )

            price = stock.get("cur_prc")

            trading_value = stock.get(
                "trde_prica"
            )

        theme_stocks.append({
            "code": stock_code,
            "name": stock.get("stk_nm", ""),
            "change_rate": change_rate,
            "price": price,
            "cumulative_trading_value": trading_value
        })

    if not theme_stocks:
        return None

    theme_stocks.sort(
        key=lambda stock: stock["change_rate"],
        reverse=True
    )

    average_change_rate = sum(
        stock["change_rate"]
        for stock in theme_stocks
    ) / len(theme_stocks)

    return {
        "code": theme.get("code"),
        "name": theme.get("name"),
        "average_change_rate": round(
            average_change_rate,
            2
        ),
        "stock_count": len(theme_stocks),
        "stocks": theme_stocks
    }


# =========================================================
# 테마 TOP4 갱신
# =========================================================

def update_theme_top4():

    global theme_results

    calculated_themes = list(
        all_theme_results.values()
    )

    calculated_themes.sort(
        key=lambda theme: theme["average_change_rate"],
        reverse=True
    )

    theme_results = calculated_themes[:4]


# =========================================================
# 종목별 테마 인덱스 생성
# =========================================================

def rebuild_stock_theme_index():

    global stock_theme_index

    stock_theme_index = {}

    for theme_index, theme in enumerate(theme_mapping):

        for raw_code in theme.get(
            "stock_codes",
            []
        ):

            stock_code = get_stock_code(raw_code)

            if not stock_code:
                continue

            stock_theme_index.setdefault(
                stock_code,
                set()
            ).add(theme_index)


# =========================================================
# 전체 테마 재계산
# TOP100 변경 및 테마 구성 변경 시 사용
# =========================================================

def recalculate_themes():

    global all_theme_results

    if not theme_mapping or not top100_stocks:

        all_theme_results = {}
        update_theme_top4()
        return

    rebuild_stock_theme_index()

    calculated = {}

    for theme_index, theme in enumerate(theme_mapping):

        result = calculate_single_theme(theme)

        if result is not None:

            calculated[theme_index] = result

    all_theme_results = calculated

    update_theme_top4()


# =========================================================
# 특정 종목이 속한 테마만 재계산
# 실시간 체결 시 사용
# =========================================================

def recalculate_themes_for_stock(stock_code):

    theme_indexes = stock_theme_index.get(
        stock_code,
        set()
    )

    if not theme_indexes:
        return False

    for theme_index in theme_indexes:

        theme = theme_mapping[theme_index]

        result = calculate_single_theme(theme)

        if result is None:

            all_theme_results.pop(
                theme_index,
                None
            )

        else:

            all_theme_results[theme_index] = result

    update_theme_top4()

    return True


# =========================================================
# TOP 30 목록 수신
# =========================================================

def handle_stocks(stocks):

    global top_stocks

    top_stocks = stocks

    print(
        f"거래대금 TOP {len(top_stocks)}개 종목 목록 갱신!"
    )


# =========================================================
# TOP 100 목록 수신
# =========================================================

def handle_top100_stocks(stocks):

    global top100_stocks

    top100_stocks = stocks

    print(
        f"테마 분석용 TOP {len(top100_stocks)}개 종목 목록 갱신!"
    )

    # TOP100 변경 시 전체 테마 재계산
    recalculate_themes()

    asyncio.create_task(
        broadcast_top100(top100_stocks)
    )

    schedule_theme_broadcast()


# =========================================================
# 인포스탁 테마 데이터 수신
# =========================================================

def handle_theme_mapping(themes):

    global theme_mapping

    theme_mapping = themes

    print(
        "인포스탁 테마 데이터 수신 완료:",
        len(theme_mapping)
    )

    # 테마 구성 변경 시 전체 인덱스 및 결과 재생성
    recalculate_themes()

    schedule_theme_broadcast()


# =========================================================
# 실시간 시장 데이터 수신
# =========================================================

def handle_market_summary_data(market_data):

    handle_market_data(market_data)


# =========================================================
# 실시간 체결 데이터 수신
# =========================================================

def handle_tick(stock_data):

    stock_code = get_stock_code(
        stock_data.get("stock_code")
    )

    if not stock_code:
        return

    stock_data["stock_code"] = stock_code

    update_minute_data(stock_data)

    latest_ticks[stock_code] = stock_data

    schedule_tick_broadcast(stock_data)

    # TOP100에 속한 종목의 체결일 때만
    # 해당 종목과 연결된 테마만 재계산
    if (
        stock_code in stock_theme_index
        and stock_code in get_top100_map()
        and theme_mapping
    ):

        updated = recalculate_themes_for_stock(
            stock_code
        )

        if updated:
            schedule_theme_broadcast()


# =========================================================
# FastAPI 시작 및 종료
# =========================================================

@asynccontextmanager
async def lifespan(app: FastAPI):

    global tick_broadcast_task
    global theme_broadcast_task
    global market_broadcast_task

    print("Market Capital Flow 시작!")

    scheduler_task = asyncio.create_task(
        minute_scheduler()
    )

    collector_task = asyncio.create_task(
        run_collector(
            on_tick=handle_tick,
            on_stocks=handle_stocks,
            on_top100=handle_top100_stocks,
            on_theme_mapping=handle_theme_mapping,
            on_market_data=handle_market_summary_data
        )
    )

    try:

        yield

    finally:

        scheduler_task.cancel()
        collector_task.cancel()

        if tick_broadcast_task is not None:
            tick_broadcast_task.cancel()

        if theme_broadcast_task is not None:
            theme_broadcast_task.cancel()

        if market_broadcast_task is not None:
            market_broadcast_task.cancel()

        with suppress(asyncio.CancelledError):
            await scheduler_task

        with suppress(asyncio.CancelledError):
            await collector_task

        if tick_broadcast_task is not None:

            with suppress(asyncio.CancelledError):
                await tick_broadcast_task

        if theme_broadcast_task is not None:

            with suppress(asyncio.CancelledError):
                await theme_broadcast_task

        if market_broadcast_task is not None:

            with suppress(asyncio.CancelledError):
                await market_broadcast_task

    print("Market Capital Flow 종료!")


app = FastAPI(
    lifespan=lifespan
)

# =========================================================
# 로그인 / 로그아웃 / 인증 상태 API
# =========================================================

@app.post("/api/auth/login")
async def login(request: Request):

    if not AUTH_USERNAME or not AUTH_SECRET_KEY or not AUTH_PASSWORD_HASH:
        return JSONResponse(
            status_code=500,
            content={"detail": "서버 인증 설정을 확인해 주세요."}
        )

    try:
        data = await request.json()
    except (ValueError, json.JSONDecodeError):
        return JSONResponse(
            status_code=400,
            content={"detail": "잘못된 요청입니다."}
        )

    username = str(data.get("username", ""))
    password = str(data.get("password", ""))

    username_valid = hmac.compare_digest(
        username,
        AUTH_USERNAME
    )

    password_valid = verify_password(password)

    if not (username_valid and password_valid):
        return JSONResponse(
            status_code=401,
            content={"detail": "아이디 또는 비밀번호가 올바르지 않습니다."}
        )

    token = create_session_token(AUTH_USERNAME)

    response = JSONResponse({
        "authenticated": True,
        "username": AUTH_USERNAME
    })

    response.set_cookie(
        key=AUTH_COOKIE_NAME,
        value=token,
        max_age=AUTH_SESSION_MAX_AGE,
        httponly=True,
        secure=is_secure_request(request),
        samesite="lax",
        path="/"
    )

    return response


@app.get("/api/auth/me")
async def auth_me(request: Request):

    username = get_authenticated_user(request)

    if not username:
        return JSONResponse(
            status_code=401,
            content={"authenticated": False}
        )

    return {
        "authenticated": True,
        "username": username
    }


@app.post("/api/auth/logout")
async def logout():

    response = JSONResponse({
        "authenticated": False
    })

    response.delete_cookie(
        key=AUTH_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax"
    )

    return response
# =========================================================
# 기본 HTTP
# =========================================================

@app.get("/")
def home():

    return {
        "message": "Market Capital Flow 서버 정상 작동!"
    }


# =========================================================
# 브라우저 WebSocket
# =========================================================

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    # 로그인 쿠키 인증
    token = websocket.cookies.get(AUTH_COOKIE_NAME)

    if not verify_session_token(token):
        await websocket.close(code=1008)
        return

    await websocket.accept()

    active_connections.add(websocket)

    print("브라우저 WebSocket 연결!")

    try:

        await websocket.send_json({
            "type": "initial",
            "stocks": top_stocks,
            "top100_stocks": top100_stocks,
            "data": list(latest_ticks.values()),
            "themes": theme_results,
            "minute_top_up": minute_top_up,
            "minute_top_down": minute_top_down,
            "market_summary": get_market_summary()
        })

        while True:

            await websocket.receive_text()

    except WebSocketDisconnect:

        print("브라우저 연결 종료!")

    finally:

        active_connections.discard(websocket)
