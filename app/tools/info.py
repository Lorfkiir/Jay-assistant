"""Погода, сеть, системные сведения."""
import datetime
import logging
import platform
import shutil
import urllib.parse

from core.net import ApiError, NetError, route_name
from core.util import IS_WINDOWS, powershell

log = logging.getLogger("info")

CODES = {0: "ясно", 1: "в основном ясно", 2: "переменная облачность", 3: "пасмурно", 45: "туман", 48: "туман",
         51: "морось", 53: "морось", 55: "морось", 61: "небольшой дождь", 63: "дождь", 65: "сильный дождь",
         66: "ледяной дождь", 67: "ледяной дождь", 71: "небольшой снег", 73: "снег", 75: "сильный снег",
         77: "снежная крупа", 80: "ливень", 81: "ливень", 82: "сильный ливень", 85: "снегопад", 86: "снегопад",
         95: "гроза", 96: "гроза с градом", 99: "гроза с градом"}

ICON = {0: "sun", 1: "sun", 2: "partly", 3: "cloud", 45: "fog", 48: "fog", 51: "rain", 53: "rain", 55: "rain", 61: "rain",
        63: "rain", 65: "rain", 66: "rain", 67: "rain", 71: "snow", 73: "snow", 75: "snow", 77: "snow", 80: "rain", 81: "rain",
        82: "rain", 85: "snow", 86: "snow", 95: "storm", 96: "storm", 99: "storm"}
WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
RATE_NAMES = {"USD": "Доллар", "EUR": "Евро", "CNY": "Юань", "GBP": "Фунт", "TRY": "Лира", "KZT": "Тенге", "JPY": "Иена",
              "CHF": "Франк", "BYN": "Бел. рубль", "UAH": "Гривна", "AED": "Дирхам", "INR": "Рупия"}


CRYPTO = {"BTC": ("bitcoin", "Биткоин"), "ETH": ("ethereum", "Эфириум"), "TON": ("the-open-network", "Toncoin"),
          "SOL": ("solana", "Solana"), "BNB": ("binancecoin", "BNB"), "XRP": ("ripple", "XRP"), "DOGE": ("dogecoin", "Dogecoin"),
          "LTC": ("litecoin", "Litecoin"), "TRX": ("tron", "TRON"), "USDT": ("tether", "Tether")}


def _per(v):
    """Цена одной единицы валюты из записи ЦБ (там бывает «за 10» и «за 100»)."""
    try:
        return float(v["Value"]) / max(1, v.get("Nominal") or 1)
    except (KeyError, TypeError, ValueError):
        return 0.0


def _thin(values, n):
    """Равномерно оставляет n точек, последняя точка сохраняется."""
    if len(values) <= n:
        return list(values)
    step = (len(values) - 1) / (n - 1)
    return [values[round(i * step)] for i in range(n)]


def degrees(x):
    n = round(float(x))
    return "0°" if n == 0 else f"{'+' if n > 0 else '−'}{abs(n)}°"


def ru_number(x, digits=2):
    return f"{x:,.{digits}f}".replace(",", " ").replace(".", ",")


GEO_SCRIPT = ("Add-Type -AssemblyName System.Device;$w=New-Object System.Device.Location.GeoCoordinateWatcher;"
              "[void]$w.TryStart($false,[TimeSpan]::FromSeconds(3));"
              "for($i=0;$i -lt 20 -and $w.Position.Location.IsUnknown;$i++){Start-Sleep -Milliseconds 150};"
              "$l=$w.Position.Location;if(-not $l.IsUnknown){'{0};{1}' -f "
              "$l.Latitude.ToString([cultureinfo]::InvariantCulture),"
              "$l.Longitude.ToString([cultureinfo]::InvariantCulture)}")


def windows_location():
    if not IS_WINDOWS:
        return None
    try:
        _, out = powershell(GEO_SCRIPT, timeout=7)
        lat, lon = out.strip().splitlines()[-1].split(";")
        return float(lat), float(lon)
    except Exception:
        return None


class Info:
    def __init__(self, net, config, locate=windows_location, show=lambda card: None):
        self.net, self.config, self.locate, self.show = net, config, locate, show
        self._cbr = {}

    def _json(self, url):
        response, _ = self.net.request("weather", "GET", url, timeout=6)
        return response.json()

    def _card(self, card):
        try:
            self.show(card)
        except Exception:
            log.exception("карточка")

    def weather(self, city: str = "", days: int = 1) -> str:
        text, card = self._weather(city, days)
        if card:
            self._card(card)
        return text

    def _weather(self, city="", days=1):
        """(текст для нейросети, поля карточки или None)."""
        place = None
        if not city:
            city = self.config.get("city", "")                    # город из настроек главнее: так сказано в подсказке, а геолокация нужна только если его нет
            if not city:
                point = self.locate()
                if point:
                    place = ("твоём районе", point[0], point[1])
        if not place:
            if not city:
                return "Ошибка: геолокация недоступна, а город в настройках не указан.", None
            found = self._json("https://geocoding-api.open-meteo.com/v1/search?count=1&language=ru&name="
                               + urllib.parse.quote(city)).get("results")
            if not found:
                return f"Ошибка: город «{city}» не найден.", None
            place = (found[0]["name"], found[0]["latitude"], found[0]["longitude"])
        days = max(1, min(int(days or 1), 7))
        data = self._json(
            f"https://api.open-meteo.com/v1/forecast?latitude={place[1]}&longitude={place[2]}&timezone=auto"
            "&current=temperature_2m,apparent_temperature,weather_code,wind_speed_10m&wind_speed_unit=ms"
            f"&daily=weather_code,temperature_2m_max,temperature_2m_min&forecast_days=7")
        cur = data["current"]
        text = (f"Погода в {place[0]}: сейчас {cur['temperature_2m']:.0f}°, ощущается как "
                f"{cur['apparent_temperature']:.0f}°, {CODES.get(cur['weather_code'], '')}, "
                f"ветер {cur['wind_speed_10m']:.0f} м/с.")
        d = data["daily"]
        for i, day in enumerate(d["time"][:days]):
            text += (f" {datetime.date.fromisoformat(day):%d.%m}: от {d['temperature_2m_min'][i]:.0f} до "
                     f"{d['temperature_2m_max'][i]:.0f}, {CODES.get(d['weather_code'][i], '')}.")
        code = cur["weather_code"]
        card = {
            "label": "Погода", "greeting": f"Погода: {place[0]}",
            "weather": {"temp": degrees(cur["temperature_2m"]), "text": CODES.get(code, ""), "icon": ICON.get(code, "cloud"),
                        "city": place[0], "details": f"ощущается как {degrees(cur['apparent_temperature'])}, ветер {cur['wind_speed_10m']:.0f} м/с, "
                                                      f"днём до {degrees(d['temperature_2m_max'][0])}"},
            "forecast": [{"day": WEEKDAYS[datetime.date.fromisoformat(day).weekday()], "icon": ICON.get(d["weather_code"][i], "cloud"),
                          "hi": degrees(d["temperature_2m_max"][i]), "lo": degrees(d["temperature_2m_min"][i])}
                         for i, day in enumerate(d["time"]) if 1 <= i <= 4]}
        return text, card

    # ---------- курсы с историей для графиков ----------
    def _cbr_day(self, day):
        """Курсы ЦБ за календарный день (архив). {} если в этот день курса нет. Прошлое не меняется — кэшируем."""
        if day in self._cbr:
            return self._cbr[day]
        got = {}
        try:
            response, _ = self.net.request("rates", "GET", f"https://www.cbr-xml-daily.ru/archive/{day:%Y/%m/%d}/daily_json.js", timeout=6)
            data = response.json()
            got = {"date": str(data.get("Date", ""))[:10], "v": {c: _per(v) for c, v in (data.get("Valute") or {}).items() if _per(v)}}
        except Exception:
            got = {}
        self._cbr[day] = got
        return got

    def _history(self, today, days=21):
        """{код: [значения по возрастанию даты]} за последние недели; из нескольких запросов параллельно."""
        from concurrent.futures import ThreadPoolExecutor

        wanted = [today - datetime.timedelta(days=i) for i in range(1, days + 1)]
        with ThreadPoolExecutor(max_workers=6) as pool:
            parts = list(pool.map(self._cbr_day, wanted))
        by_date = {p["date"]: p["v"] for p in parts if p and p.get("date")}
        series = {}
        for date in sorted(by_date):
            for code, value in by_date[date].items():
                series.setdefault(code, []).append(value)
        return series

    def rates_data(self, codes=""):
        """(текст, строки карточки, дата). В строках есть spark — значения для графика."""
        wanted = [c.strip().upper() for c in (codes or "USD,EUR,CNY").replace(";", ",").split(",") if c.strip()][:6] or ["USD", "EUR", "CNY"]
        response, _ = self.net.request("rates", "GET", "https://www.cbr-xml-daily.ru/daily_json.js", timeout=8)
        data = response.json()
        table = data.get("Valute") or {}
        date = datetime.datetime.fromisoformat(data["Date"]).date() if data.get("Date") else datetime.date.today()
        try:
            history = self._history(date)
        except Exception:
            history = {}
        rows, lines = [], []
        for code in wanted:
            v = table.get(code)
            if not v:
                continue
            try:
                per = max(1, v.get("Nominal") or 1)
                value, prev = float(v["Value"]) / per, float(v.get("Previous", v["Value"])) / per
            except (KeyError, TypeError, ValueError):
                continue
            delta = value - prev
            digits = 2 if value >= 1 else 4
            sign = "+" if delta > 0 else "−" if delta < 0 else ""
            direction = "up" if delta > 0.00005 else "down" if delta < -0.00005 else "flat"
            name = RATE_NAMES.get(code, code)
            series = (history.get(code, []) + [value])[-15:]
            row = {"name": name, "value": ru_number(value, digits) + " ₽", "delta": sign + ru_number(abs(delta), digits), "dir": direction}
            if len(series) >= 4:
                row.update(spark=[round(x, 4) for x in series], span=f"{len(series)} дн.")
            rows.append(row)
            lines.append(f"{name} {ru_number(value, digits)} ₽ ({sign}{ru_number(abs(delta), digits)} к прошлому дню)")
        return "Курс ЦБ РФ на " + f"{date:%d.%m.%Y}: " + "; ".join(lines) + ".", rows, date

    def rates(self, codes: str = "") -> str:
        """Курсы валют ЦБ РФ (открытые данные, ключ не нужен) с графиками за две-три недели."""
        text, rows, date = self.rates_data(codes)
        if not rows:
            return "Ошибка: таких валют в данных ЦБ нет."
        self._card({"label": "Курсы валют", "greeting": f"Курс ЦБ на {date:%d.%m}", "rates": rows,
                    "note": "Официальные курсы Банка России. Нажми на валюту — график."})
        return text

    def crypto_data(self, coins=""):
        """(текст, строки карточки) по криптовалютам в долларах: цена, изменение за сутки и график за неделю (CoinGecko, без ключа)."""
        want = [c.strip().upper() for c in (coins or "BTC,ETH,TON,SOL").replace(";", ",").split(",") if c.strip()][:8] or ["BTC", "ETH"]
        want = [c for c in want if c in CRYPTO]
        if not want:
            return "Ошибка: такой монеты нет в списке: " + ", ".join(CRYPTO) + ".", []
        ids = ",".join(CRYPTO[c][0] for c in want)
        response, _ = self.net.request("rates", "GET", "https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&sparkline=true"
                                       f"&price_change_percentage=24h&ids={ids}", timeout=10)
        by_id = {m.get("id"): m for m in response.json() if isinstance(m, dict)}
        rows, lines = [], []
        for code in want:
            m = by_id.get(CRYPTO[code][0])
            try:
                price = float(m["current_price"])
            except (TypeError, KeyError, ValueError):
                continue
            ch = m.get("price_change_percentage_24h_in_currency", m.get("price_change_percentage_24h"))
            try:
                ch = float(ch)
            except (TypeError, ValueError):
                ch = 0.0
            sign = "+" if ch > 0 else "−" if ch < 0 else ""
            direction = "up" if ch > .005 else "down" if ch < -.005 else "flat"
            digits = 0 if price >= 1000 else 2 if price >= 1 else 4
            name = CRYPTO[code][1]
            row = {"name": name, "value": ru_number(price, digits) + " $", "delta": f"{sign}{ru_number(abs(ch), 1)}%", "dir": direction}
            spark = [x for x in ((m.get("sparkline_in_7d") or {}).get("price") or []) if isinstance(x, (int, float))]
            if len(spark) >= 6:
                row.update(spark=[round(x, 4) for x in _thin(spark, 42)], span="7 дн.")
            rows.append(row)
            lines.append(f"{name} {ru_number(price, digits)} $ ({sign}{ru_number(abs(ch), 1)}% за сутки)")
        if not rows:
            return "Ошибка: курсы криптовалют не получены.", []
        return "Криптовалюты (в долларах): " + "; ".join(lines) + ".", rows

    def crypto(self, coins: str = "") -> str:
        text, rows = self.crypto_data(coins)
        if rows:
            self._card({"label": "Криптовалюты", "greeting": "Курс криптовалют", "crypto": rows,
                        "note": "Цены в долларах, график за неделю. Данные CoinGecko."})
        return text

    def briefing_fields(self, city="", crypto="", rates="USD,EUR,CNY"):
        """Погода, курсы и крипта для сводки напрямую из источников, не через нейросеть: так они есть в сводке всегда.
        Источники опрашиваются одновременно, каждый независим: если один недоступен, остальные всё равно приходят."""
        from concurrent.futures import ThreadPoolExecutor

        def weather():
            _, wx = self._weather(city)
            return {"weather": wx["weather"], "forecast": wx["forecast"]} if wx else {}

        def money():
            _, rows, _ = self.rates_data(rates)
            return {"rates": rows} if rows else {}

        def coins():
            _, rows = self.crypto_data(crypto)
            return {"crypto": rows} if rows else {}

        jobs = {"погода": weather, "курсы": money}
        if crypto:
            jobs["крипта"] = coins
        out = {}
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = {name: pool.submit(fn) for name, fn in jobs.items()}
            for name, future in futures.items():
                try:
                    out.update(future.result(timeout=15))
                except Exception as e:
                    log.info("%s для сводки: %s", name, e)
        return out

    def network(self) -> str:
        try:
            _, route = self.net.request("check", "GET", "https://api.open-meteo.com/v1/forecast?latitude=0"
                                        "&longitude=0", timeout=5)
            return f"Интернет есть, маршрут: {route_name(route)}."
        except (NetError, ApiError) as e:
            return f"Проблема с сетью: {e}"

    def busy(self) -> str:
        """Что нагружает компьютер: больше всего процессора и памяти. Только чтение."""
        if not IS_WINDOWS:
            return "Ошибка: список процессов доступен только в Windows."
        script = ("$p=Get-CimInstance Win32_PerfFormattedData_PerfProc_Process|?{$_.Name -notin '_Total','Idle'};"
                  "$c=$p|sort PercentProcessorTime -desc|select -first 5 Name,PercentProcessorTime;"
                  "$m=Get-Process|sort WS -desc|select -first 5 Name,@{n='MB';e={[int]($_.WS/1MB)}};"
                  "@{cpu=@($c);ram=@($m)}|ConvertTo-Json -Compress -Depth 4")
        try:
            code, out = powershell(script, timeout=20)
            import json
            data = json.loads(out.strip().splitlines()[-1])
        except Exception as e:
            log.info("процессы: %s", e)
            return "Ошибка: не удалось получить список процессов."
        def rows(x):
            return x if isinstance(x, list) else [x] if x else []
        cpu = ", ".join(f"{r['Name']} {r['PercentProcessorTime']}%" for r in rows(data.get("cpu")))
        ram = ", ".join(f"{r['Name']} {r['MB']} МБ" for r in rows(data.get("ram")))
        return f"Больше всего процессора: {cpu}. Больше всего памяти: {ram}."

    def system(self) -> str:
        now = datetime.datetime.now()
        total, _, free = shutil.disk_usage("C:\\" if IS_WINDOWS else "/")
        parts = [f"Время {now:%H:%M}, дата {now:%d.%m.%Y}", f"{platform.system()} {platform.release()}",
                 f"на системном диске свободно {free / 2**30:.0f} из {total / 2**30:.0f} ГБ"]
        if IS_WINDOWS:
            import ctypes

            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
                    (n, ctypes.c_ulonglong) for n in ("total", "avail", "tp", "ap", "tv", "av", "ev")]

            class Power(ctypes.Structure):
                _fields_ = [("ac", ctypes.c_byte), ("flag", ctypes.c_byte), ("percent", ctypes.c_ubyte),
                            ("r", ctypes.c_byte), ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]

            mem, power = Status(), Power()
            mem.length = ctypes.sizeof(mem)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                parts.append(f"память занята на {mem.load}% из {mem.total / 2**30:.0f} ГБ")
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power)) and power.percent <= 100:
                parts.append(f"батарея {power.percent}%")
        return ", ".join(parts) + "."
