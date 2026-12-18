
import { useEffect, useState } from 'react'
import './App.css'

function App() {
  const [liveStocks, setLiveStocks] = useState({})
  const [topStocks, setTopStocks] = useState([])
  const [top100Stocks, setTop100Stocks] = useState([])
  const [minuteTopUp, setMinuteTopUp] = useState([])
  const [minuteTopDown, setMinuteTopDown] = useState([])
  const [themeResults, setThemeResults] = useState([])
  const [marketSummary, setMarketSummary] = useState(null)
  const [connectionStatus, setConnectionStatus] = useState('연결 중')

  // 로그인 상태
  const [authChecking, setAuthChecking] = useState(true)
  const [isAuthenticated, setIsAuthenticated] = useState(false)
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [authError, setAuthError] = useState('')
  const [authSubmitting, setAuthSubmitting] = useState(false)

  // 최초 접속 시 로그인 상태 확인
  useEffect(() => {
    let cancelled = false

    const checkAuthentication = async () => {
      try {
        const response = await fetch('/api/auth/me', {
          method: 'GET',
          credentials: 'same-origin'
        })

        if (!cancelled) {
          setIsAuthenticated(response.ok)
        }
      } catch (error) {
        if (!cancelled) {
          setAuthError('서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.')
        }
      } finally {
        if (!cancelled) {
          setAuthChecking(false)
        }
      }
    }

    checkAuthentication()

    return () => {
      cancelled = true
    }
  }, [])

  // 로그인 처리
  const handleLogin = async (event) => {
    event.preventDefault()

    if (authSubmitting) return

    setAuthSubmitting(true)
    setAuthError('')

    try {
      const response = await fetch('/api/auth/login', {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({
          username,
          password
        })
      })

      const result = await response.json()

      if (!response.ok) {
        setAuthError(
          result.detail || '로그인에 실패했습니다.'
        )
        return
      }

      setPassword('')
      setIsAuthenticated(true)
    } catch (error) {
      setAuthError('서버에 연결할 수 없습니다. 다시 시도해 주세요.')
    } finally {
      setAuthSubmitting(false)
    }
  }

  // 로그아웃 처리
  const handleLogout = async () => {
    try {
      const response = await fetch('/api/auth/logout', {
        method: 'POST',
        credentials: 'same-origin'
      })

      if (!response.ok) {
        setAuthError('로그아웃에 실패했습니다. 다시 시도해 주세요.')
        return
      }

      setIsAuthenticated(false)
      setUsername('')
      setPassword('')
      setAuthError('')
      setConnectionStatus('연결 종료')
    } catch (error) {
      setAuthError('서버에 연결할 수 없습니다.')
    }
  }

  // 서버 시장 요약 데이터 구조에 맞춰 값 추출
  const getMarket = (market) => marketSummary?.[market] || {}
  const getMarketIndex = (market) => getMarket(market)?.index || {}
  const getMarketBreadth = (market) => getMarket(market)?.breadth || {}

  // 지수 등락률 표시
  const formatIndexRate = (market) => {
    const rate = Number(getMarketIndex(market).change_rate)

    if (!Number.isFinite(rate)) return '-'

    return `${rate > 0 ? '+' : ''}${rate.toFixed(2)}%`
  }

  // 시장 거래대금 표시
  const formatMarketValue = (value) => {
    const number = Number(value || 0)

    if (!Number.isFinite(number) || number === 0) return '-'

    return `${(number / 1000000000000).toFixed(2)}조 원`
  }

  const marketTotals = marketSummary?.market_totals || {}

  const kospiValue = getMarketBreadth('kospi').cumulative_trading_value
  const kosdaqValue = getMarketBreadth('kosdaq').cumulative_trading_value

  const totalAdvancing = Number(
    marketTotals.advancing_count ?? (
      Number(getMarketBreadth('kospi').advancing_count || 0) +
      Number(getMarketBreadth('kosdaq').advancing_count || 0)
    )
  )

  const totalUnchanged = Number(
    marketTotals.unchanged_count ?? (
      Number(getMarketBreadth('kospi').unchanged_count || 0) +
      Number(getMarketBreadth('kosdaq').unchanged_count || 0)
    )
  )

  const totalDeclining = Number(
    marketTotals.declining_count ?? (
      Number(getMarketBreadth('kospi').declining_count || 0) +
      Number(getMarketBreadth('kosdaq').declining_count || 0)
    )
  )

  // TOP 30 등락률 내림차순 정렬
  const sortedStocks = [...topStocks].sort((a, b) => {
    const rateA = Number(
      liveStocks[a.code]?.change_rate ??
      String(a.change || '0').replace('%', '')
    )

    const rateB = Number(
      liveStocks[b.code]?.change_rate ??
      String(b.change || '0').replace('%', '')
    )

    return rateB - rateA
  })

  // 로그인 인증이 완료된 경우에만 WebSocket 연결
  useEffect(() => {
    if (!isAuthenticated) return

    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const wsUrl = `${protocol}//${window.location.host}/ws`

    const ws = new WebSocket(wsUrl)

    ws.onopen = () => {
      setConnectionStatus('연결됨')
    }

    ws.onmessage = (event) => {
      let message

      try {
        message = JSON.parse(event.data)
      } catch (error) {
        console.error('WebSocket 메시지 JSON 파싱 오류:', error)
        return
      }

      // 최초 연결 데이터
      if (message.type === 'initial') {
        const stockList = (message.stocks || []).map((stock, index) => ({
          rank: index + 1,
          name: stock.stk_nm,
          code: stock.stk_cd,
          price: Math.abs(Number(stock.cur_prc || 0)).toLocaleString('ko-KR'),
          change: `${Number(stock.flu_rt || 0).toFixed(2)}%`,
          value: stock.trde_prica,
          color: Number(stock.flu_rt) >= 0 ? 'up' : 'down'
        }))

        setTopStocks(stockList)
        setTop100Stocks(message.top100_stocks || [])

        const initialData = {}

        ;(message.data || []).forEach((stock) => {
          initialData[stock.stock_code] = stock
        })

        setLiveStocks(initialData)
        setThemeResults(message.themes || [])
        setMinuteTopUp(message.minute_top_up || [])
        setMinuteTopDown(message.minute_top_down || [])
        setMarketSummary(message.market_summary || null)
      }

      // 시장 요약 실시간 갱신
      else if (message.type === 'market_summary_update') {
        setMarketSummary(message.market_summary || null)
      }

      // TOP 100 갱신
      else if (message.type === 'top100_update') {
        setTop100Stocks(message.top100_stocks || [])
      }

      // 테마 TOP 4 갱신
      else if (message.type === 'theme_update') {
        setThemeResults(message.themes || [])
      }

      // 1분 거래대금 상승·하락 TOP 10 갱신
      else if (message.type === 'minute_ranking_update') {
        setMinuteTopUp(message.minute_top_up || [])
        setMinuteTopDown(message.minute_top_down || [])
      }

      // 실시간 체결 데이터
      else if (message.stock_code) {
        setLiveStocks((previous) => ({
          ...previous,
          [message.stock_code]: message
        }))
      }
    }

    ws.onclose = () => {
      setConnectionStatus('연결 종료')
    }

    ws.onerror = () => {
      setConnectionStatus('연결 오류')
    }

    return () => {
      ws.close()
    }
  }, [isAuthenticated])

  // 거래대금 숫자 표시
  const formatTradingValue = (value) => {
    const number = Number(value || 0)

    return `${(number / 100000000).toFixed(1)}억`
  }

  // 직전 1분 대비 거래대금 증가율
  const formatGrowthRate = (value) => {
    if (value === '신규') return '신규'

    const number = Number(value || 0)

    return `${number > 0 ? '+' : ''}${number.toFixed(1)}%`
  }

  // 상승·하락 순위 테이블
  const renderMinuteRanking = (items, direction) => {
    const isUp = direction === 'up'
    const title = isUp ? '상승 TOP 10' : '하락 TOP 10'

    return (
      <div className="panel minute-ranking-panel">
        <div className="panel-heading">
          <div>
            <span className="eyebrow">ONE MINUTE CAPITAL FLOW</span>
            <h3>{title}</h3>

            <span className="minute-condition">
              1분 거래대금 20억 원 이상 · {isUp ? '양봉' : '음봉'} 종목 기준
            </span>
          </div>

          <span className={`minute-status ${isUp ? 'up' : 'down'}`}>
            LIVE
          </span>
        </div>

        <div className="minute-ranking-table">
          <div className="minute-ranking-header">
            <span>순위</span>
            <span>종목명</span>
            <span>거래대금</span>
            <span>등락률</span>
            <span>직전 분 대비</span>
          </div>

          {Array.from({ length: 10 }, (_, index) => {
            const stock = items[index]

            if (!stock) {
              return (
                <div
                  className="minute-ranking-row empty"
                  key={`empty-${index}`}
                >
                  <span></span>
                  <span></span>
                  <span></span>
                  <span></span>
                  <span></span>
                </div>
              )
            }

            const changeRate = Number(stock.change_rate || 0)
            const growth = stock.trading_value_change_rate
            const isNew = stock.is_new

            return (
              <div
                className="minute-ranking-row"
                key={stock.stock_code}
              >
                <span className="minute-ranking-rank">
                  {index + 1}
                </span>

                <div className="minute-ranking-name">
                  <strong>{stock.stock_name}</strong>

                  {isNew && (
                    <span className="new-tag">NEW</span>
                  )}

                  <small>{stock.stock_code}</small>
                </div>

                <strong className="minute-trading-value">
                  {formatTradingValue(stock.trading_value)}
                </strong>

                <strong className={isUp ? 'up' : 'down'}>
                  {changeRate > 0 ? '+' : ''}
                  {changeRate.toFixed(2)}%
                </strong>

                <span
                  className={
                    growth === '신규'
                      ? 'growth-new'
                      : Number(growth) > 0
                        ? 'up'
                        : Number(growth) < 0
                          ? 'down'
                          : ''
                  }
                >
                  {formatGrowthRate(growth)}
                </span>
              </div>
            )
          })}
        </div>
      </div>
    )
  }

  // 로그인 상태 확인 중
  if (authChecking) {
    return (
      <div className="login-screen">
        <div className="login-card">
          <div className="brand-icon">M</div>
          <h1>MARKET CAPITAL FLOW</h1>
          <p>로그인 상태를 확인하고 있습니다.</p>
        </div>
      </div>
    )
  }

  // 로그인 화면
  if (!isAuthenticated) {
    return (
      <div className="login-screen">
        <div className="login-card">
          <div className="brand-icon">M</div>

          <h1>MARKET CAPITAL FLOW</h1>
          <span className="login-subtitle">
            REAL-TIME MARKET INTELLIGENCE
          </span>

          <div className="login-divider"></div>

          <h2>로그인</h2>
          <p>서비스 이용을 위해 로그인해 주세요.</p>

          <form className="login-form" onSubmit={handleLogin}>
            <label htmlFor="login-username">아이디</label>

            <input
              id="login-username"
              type="text"
              value={username}
              onChange={(event) => setUsername(event.target.value)}
              placeholder="아이디 입력"
              autoComplete="username"
              required
            />

            <label htmlFor="login-password">비밀번호</label>

            <input
              id="login-password"
              type="password"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="비밀번호 입력"
              autoComplete="current-password"
              required
            />

            {authError && (
              <div className="login-error">
                {authError}
              </div>
            )}

            <button
              type="submit"
              disabled={authSubmitting}
            >
              {authSubmitting ? '로그인 중...' : '로그인'}
            </button>
          </form>

          <div className="login-footer">
            MARKET CAPITAL FLOW · PRIVATE ACCESS
          </div>
        </div>
      </div>
    )
  }

  // 로그인 성공 후 기존 대시보드
  return (
    <div className="dashboard">
      <header className="topbar">
        <div className="brand">
          <div className="brand-icon">M</div>

          <div>
            <h1>MARKET CAPITAL FLOW</h1>
            <span>REAL-TIME MARKET INTELLIGENCE</span>
          </div>
        </div>

        <div className="market-status">
          <span className="status-dot"></span>

          {connectionStatus === '연결됨'
            ? 'LIVE CONNECTED'
            : connectionStatus}

          <span className="market-time">
            KOSPI / KOSDAQ
          </span>

          <button
            className="logout-button"
            onClick={handleLogout}
            type="button"
          >
            로그아웃
          </button>
        </div>
      </header>

      <main className="main-content">
        <section className="page-heading">
          <div>
            <span className="eyebrow">MARKET OVERVIEW</span>

            <h2>시장 자금 흐름 분석</h2>

            <p>
              거래대금 집중도와 시장 주도 종목을 실시간으로 추적합니다.
            </p>
          </div>

          <div className="update-label">
            LIVE DATA · THEME ANALYSIS
          </div>
        </section>

        {/* 시장 요약: 3개 카드 */}
        <section className="summary-grid">

          {/* 1번 카드: 코스피·코스닥 지수 */}
          <div className="summary-card">
            <div className="summary-card-heading">
              <span>시장 지수 등락률</span>
              <small>MARKET INDEX</small>
            </div>

            <div className="summary-market-row">
              <span className="market-name">코스피</span>

              <strong
                className={`market-rate ${
                  Number(getMarketIndex('kospi').change_rate) >= 0
                    ? 'up'
                    : 'down'
                }`}
              >
                {formatIndexRate('kospi')}
              </strong>
            </div>

            <div className="summary-market-row">
              <span className="market-name">코스닥</span>

              <strong
                className={`market-rate ${
                  Number(getMarketIndex('kosdaq').change_rate) >= 0
                    ? 'up'
                    : 'down'
                }`}
              >
                {formatIndexRate('kosdaq')}
              </strong>
            </div>
          </div>

          {/* 2번 카드: 시장별 전체 거래대금 */}
          <div className="summary-card">
            <div className="summary-card-heading">
              <span>시장 전체 거래대금</span>
              <small>TRADING VALUE</small>
            </div>

            <div className="summary-market-row">
              <span className="market-name">코스피</span>

              <strong className="market-value">
                {formatMarketValue(kospiValue)}
              </strong>
            </div>

            <div className="summary-market-row">
              <span className="market-name">코스닥</span>

              <strong className="market-value">
                {formatMarketValue(kosdaqValue)}
              </strong>
            </div>
          </div>

          {/* 3번 카드: 상승·하락·보합 종목 수 */}
          <div className="summary-card">
            <div className="summary-card-heading">
              <span>시장 전체 종목 현황</span>
              <small>MARKET BREADTH</small>
            </div>

            <div className="breadth-stats">
              <div className="breadth-stat">
                <span>상승</span>
                <strong className="up">
                  {totalAdvancing.toLocaleString('ko-KR')}
                </strong>
                <small>종목</small>
              </div>

              <div className="breadth-stat">
                <span>하락</span>
                <strong className="down">
                  {totalDeclining.toLocaleString('ko-KR')}
                </strong>
                <small>종목</small>
              </div>

              <div className="breadth-stat">
                <span>보합</span>
                <strong className="unchanged">
                  {totalUnchanged.toLocaleString('ko-KR')}
                </strong>
                <small>종목</small>
              </div>
            </div>
          </div>

        </section>

        {/* 기존 좌우 배치 유지 */}
        <section className="content-grid">

          {/* 왼쪽: 누적거래대금 TOP 30 */}
          <div className="panel ranking-panel">
            <div className="panel-heading">
              <div>
                <span className="eyebrow">TRADING VALUE RANK</span>
                <h3>당일 누적거래대금 TOP 30</h3>
              </div>

              <span className="panel-tag">TOP 30</span>
            </div>

            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>순위</th>
                    <th>종목명</th>
                    <th>현재가</th>
                    <th>등락률</th>
                    <th>누적 거래대금</th>
                  </tr>
                </thead>

                <tbody>
                  {sortedStocks.map((stock, index) => {
                    const live = liveStocks[stock.code]

                    const price = live
                      ? Math.abs(Number(live.price)).toLocaleString('ko-KR')
                      : stock.price

                    const changeRate = live
                      ? `${Number(live.change_rate).toFixed(2)}%`
                      : stock.change

                    const color = live
                      ? Number(live.change_rate) >= 0
                        ? 'up'
                        : 'down'
                      : stock.color

                    const liveTradingValue = Number(
                      live?.cumulative_trading_value || 0
                    )

                    const restTradingValue = Number(stock.value || 0)

                    const tradingValue = formatTradingValue(
                      liveTradingValue > 0
                        ? liveTradingValue
                        : restTradingValue
                    )

                    return (
                      <tr key={stock.code}>
                        <td>{index + 1}</td>

                        <td>
                          <strong>{stock.name}</strong>
                          <small>{stock.code}</small>
                        </td>

                        <td>{price}</td>

                        <td className={color}>
                          {changeRate}
                        </td>

                        <td>{tradingValue}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          </div>

          {/* 오른쪽: 테마 TOP 4 + 상승·하락 TOP 10 */}
          <div className="theme-column">

            {/* 인포스탁 테마 TOP 4 */}
            <div className="panel theme-panel">
              <div className="panel-heading">
                <div>
                  <span className="eyebrow">THEME CAPITAL FLOW</span>
                  <h3>평균 등락률 상위 4개 테마</h3>
                </div>

                <span className="panel-tag">LIVE TOP 4</span>
              </div>

              <div className="theme-list">
                {themeResults.length > 0 ? (
                  themeResults.map((theme, index) => {
                    const rate = Number(
                      theme.average_change_rate || 0
                    )

                    const color = rate >= 0 ? 'up' : 'down'

                    const maxRate = Math.max(
                      ...themeResults.map(item =>
                        Math.abs(
                          Number(item.average_change_rate || 0)
                        )
                      ),
                      1
                    )

                    const width = Math.max(
                      Math.abs(rate) / maxRate * 100,
                      2
                    )

                    return (
                      <div
                        className="theme-item"
                        key={theme.code}
                      >
                        <div className="theme-info">
                          <strong>
                            {index + 1}. {theme.name}
                          </strong>

                          <span className={color}>
                            {rate > 0 ? '+' : ''}
                            {rate.toFixed(2)}%
                          </span>
                        </div>

                        <div className="theme-bar">
                          <div
                            style={{
                              width: `${width}%`,
                              backgroundColor: rate >= 0
                                ? '#16a34a'
                                : '#dc2626'
                            }}
                          ></div>
                        </div>

                        <small>
                          TOP 100 포함 종목 {theme.stock_count}개
                        </small>

                        <div
                          className="theme-stock-list"
                          style={{
                            marginTop: '8px',
                            paddingLeft: '8px'
                          }}
                        >
                          {(theme.stocks || []).map((stock) => (
                            <div
                              key={stock.code}
                              style={{
                                display: 'flex',
                                justifyContent: 'space-between',
                                gap: '8px',
                                padding: '4px 0',
                                fontSize: '12px'
                              }}
                            >
                              <span>
                                {stock.name}

                                <small style={{ marginLeft: '5px' }}>
                                  {stock.code}
                                </small>
                              </span>

                              <strong
                                className={
                                  Number(stock.change_rate) >= 0
                                    ? 'up'
                                    : 'down'
                                }
                              >
                                {Number(stock.change_rate) > 0 ? '+' : ''}
                                {Number(stock.change_rate).toFixed(2)}%
                              </strong>
                            </div>
                          ))}
                        </div>
                      </div>
                    )
                  })
                ) : (
                  <div style={{ padding: '20px 0' }}>
                    <strong>테마 데이터 수집 중</strong>

                    <p>
                      인포스탁 테마 구성 종목을 조회하고 있습니다.
                    </p>

                    <small>
                      최초 수집이 완료되면 평균 등락률 TOP 4가 표시됩니다.
                    </small>
                  </div>
                )}
              </div>
            </div>

            {/* 테마 바로 아래 상승·하락 TOP 10 */}
            <section className="minute-ranking-grid">
              {renderMinuteRanking(minuteTopUp, 'up')}
              {renderMinuteRanking(minuteTopDown, 'down')}
            </section>

          </div>
        </section>

        <footer>
          MARKET CAPITAL FLOW · DEVELOPMENT VERSION 0.1
        </footer>
      </main>
    </div>
  )
}

export default App
