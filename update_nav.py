import json
import re
import ssl
from datetime import date, timedelta
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter


# ==========================================
# 基础配置
# ==========================================

PAGE_URL = (
    "https://bankofbeijing.com.cn/"
    "personal/second/lcjz"
    "?column=1549644340891176960"
)

API_URL = (
    "https://bankofbeijing.com.cn/"
    "api/wealth/callJz"
)

TITLE_ID = "1549644340891176960"

PRODUCTS_FILE = Path("products.json")
SEED_FILE = Path("nav_data.json")
HISTORY_FILE = Path("nav_history.json")
INDEX_FILE = Path("index.html")


# ==========================================
# 兼容北京银行旧版SSL
# ==========================================

class LegacySSLAdapter(HTTPAdapter):
    """兼容北京银行网站的旧版SSL协商方式。"""

    def create_ssl_context(self):
        context = ssl.create_default_context()

        legacy_option = getattr(
            ssl,
            "OP_LEGACY_SERVER_CONNECT",
            0x4,
        )
        context.options |= legacy_option

        try:
            context.set_ciphers("DEFAULT@SECLEVEL=1")
        except ssl.SSLError:
            pass

        return context

    def init_poolmanager(
        self,
        connections,
        maxsize,
        block=False,
        **pool_kwargs,
    ):
        pool_kwargs["ssl_context"] = self.create_ssl_context()

        return super().init_poolmanager(
            connections,
            maxsize,
            block=block,
            **pool_kwargs,
        )

    def proxy_manager_for(
        self,
        proxy,
        **proxy_kwargs,
    ):
        proxy_kwargs["ssl_context"] = self.create_ssl_context()

        return super().proxy_manager_for(
            proxy,
            **proxy_kwargs,
        )


SESSION = requests.Session()

SESSION.mount(
    "https://bankofbeijing.com.cn/",
    LegacySSLAdapter(),
)

SESSION.headers.update(
    {
        "User-Agent": (
            "Mozilla/5.0 "
            "(Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 "
            "(KHTML, like Gecko) "
            "Chrome/130.0.0.0 Safari/537.36"
        ),
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
)


# ==========================================
# 产品清单
# ==========================================

def load_products():
    """读取products.json中所有启用产品。"""

    if not PRODUCTS_FILE.exists():
        raise RuntimeError("没有找到 products.json")

    products = json.loads(
        PRODUCTS_FILE.read_text(encoding="utf-8")
    )

    if not isinstance(products, list):
        raise RuntimeError(
            "products.json最外层必须是数组"
        )

    enabled_products = []

    for product in products:
        if not isinstance(product, dict):
            continue

        if not product.get("enabled", True):
            continue

        name = str(
            product.get("name", "")
        ).strip()

        share_code = str(
            product.get("share_code", "")
        ).strip()

        registration_code = str(
            product.get("registration_code", "")
        ).strip()

        if not name or not share_code:
            continue

        enabled_products.append(
            {
                "name": name,
                "share_code": share_code,
                "registration_code": registration_code,
            }
        )

    if not enabled_products:
        raise RuntimeError(
            "products.json中没有启用产品"
        )

    return enabled_products


# ==========================================
# 历史数据
# ==========================================

def load_history():
    """优先读取nav_history.json。"""

    if HISTORY_FILE.exists():
        history = json.loads(
            HISTORY_FILE.read_text(
                encoding="utf-8"
            )
        )

        if isinstance(history, dict):
            return history

    history = {}

    if not SEED_FILE.exists():
        return history

    seed_data = json.loads(
        SEED_FILE.read_text(
            encoding="utf-8"
        )
    )

    for product in seed_data.get(
        "products",
        [],
    ):
        code = str(
            product.get("share_code", "")
        ).strip()

        nav_date = str(
            product.get("nav_date", "")
        ).strip()

        unit_nav = product.get("unit_nav")

        wan_return = product.get(
            "wan_return",
            0,
        )

        if (
            not code
            or not nav_date
            or unit_nav in (None, "")
        ):
            continue

        history[code] = [
            {
                "date": nav_date,
                "nav": float(unit_nav),
                "wan_return": float(
                    wan_return
                ),
            }
        ]

    return history


# ==========================================
# 北京银行净值接口
# ==========================================

def prepare_session():
    """访问公开净值页面建立普通会话。"""

    try:
        response = SESSION.get(
            PAGE_URL,
            timeout=30,
        )

        print(
            "北京银行净值页面预访问：",
            response.status_code,
        )

    except Exception as error:
        print(
            "页面预访问提示：",
            type(error).__name__,
            error,
        )


def get_bob_wealth_nav_records(share_code):
    """读取北银理财 navlist 历史净值，记录中可能包含资产净值。"""

    url = (
        "https://www.beijingbobwealth.com.cn"
        "/bylc-api/product/navlist"
    )
    params = {
        "pageSize": 60,
        "pageNumber": 1,
        "PROD_CODE": share_code,
    }
    headers = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Referer": (
            "https://www.beijingbobwealth.com.cn/"
            "xxpl/cpgg/jzgg/index.html"
        ),
        "X-Requested-With": "XMLHttpRequest",
    }

    response = SESSION.get(
        url,
        params=params,
        headers=headers,
        timeout=30,
    )
    response.raise_for_status()
    rows = response.json().get("data", {}).get("list", [])

    records = []
    for row in rows:
        product_code = str(row.get("PROD_CODE", "")).strip()
        nav_date = str(row.get("NAV_DATE", "")).strip()
        nav_value = row.get("NAV")
        asset_value = row.get("ASSET_VAL")

        if product_code != share_code:
            continue
        if not re.fullmatch(r"\d{8}", nav_date):
            continue

        try:
            nav_number = float(nav_value)
        except (TypeError, ValueError):
            continue
        if nav_number <= 0:
            continue

        item = {
            "date": (
                f"{nav_date[0:4]}-"
                f"{nav_date[4:6]}-"
                f"{nav_date[6:8]}"
            ),
            "nav": nav_number,
            "nav_source": "北银理财",
        }

        try:
            asset_number = float(asset_value)
            if asset_number > 0:
                item["asset_size_wan"] = round(
                    asset_number / 10000,
                    2,
                )
                item["asset_date"] = item["date"]
        except (TypeError, ValueError):
            pass

        records.append(item)

    return records


def get_bank_of_beijing_nav_records(share_code):
    """读取北京银行 callJz 历史净值。"""

    payload = {
        "pageNum": 1,
        "pageSize": 60,
        "titleId": TITLE_ID,
        "prodCode": share_code,
        "channel": 1,
        "language": "CN",
    }
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
        "Origin": "https://bankofbeijing.com.cn",
        "Referer": PAGE_URL,
    }

    response = SESSION.post(
        API_URL,
        json=payload,
        headers=headers,
        timeout=30,
    )
    response.raise_for_status()
    result = response.json()
    if result.get("code") != 0:
        return []

    records = []
    for row in result.get("data", {}).get("records", []):
        product_code = str(row.get("prdcode", "")).strip()
        nav_date = str(row.get("navTime", "")).strip()
        nav_value = row.get("nav")

        if product_code != share_code:
            continue
        if not re.fullmatch(r"\d{8}", nav_date):
            continue

        try:
            nav_number = float(nav_value)
        except (TypeError, ValueError):
            continue
        if nav_number <= 0:
            continue

        records.append(
            {
                "date": (
                    f"{nav_date[0:4]}-"
                    f"{nav_date[4:6]}-"
                    f"{nav_date[6:8]}"
                ),
                "nav": nav_number,
                "nav_source": "北京银行",
            }
        )

    return records


def get_nav_records(share_code):
    """同时查询两套接口并按日期合并，保留更新日期更晚的净值。"""

    bob_records = []
    bank_records = []

    try:
        bob_records = get_bob_wealth_nav_records(share_code)
    except Exception as error:
        print(
            f"{share_code}：北银理财接口失败："
            f"{type(error).__name__}: {error}"
        )

    try:
        bank_records = get_bank_of_beijing_nav_records(share_code)
    except Exception as error:
        print(
            f"{share_code}：北京银行接口失败："
            f"{type(error).__name__}: {error}"
        )

    record_map = {}

    # 先放北京银行净值，再用同日期的北银理财记录补充资产净值。
    for record in bank_records:
        record_map[record["date"]] = dict(record)

    for record in bob_records:
        date_value = record["date"]
        existing = record_map.get(date_value)

        if existing is None:
            record_map[date_value] = dict(record)
            continue

        # 同一天两套接口净值冲突时，优先北银理财官方净值。
        existing["nav"] = record["nav"]
        existing["nav_source"] = record.get(
            "nav_source",
            "北银理财",
        )
        if record.get("asset_size_wan") is not None:
            existing["asset_size_wan"] = record["asset_size_wan"]
            existing["asset_date"] = record.get(
                "asset_date",
                date_value,
            )

    merged_records = sorted(
        record_map.values(),
        key=lambda item: item["date"],
    )

    if merged_records:
        latest = merged_records[-1]
        bob_latest = bob_records[-1]["date"] if bob_records else "无"
        bank_latest = bank_records[-1]["date"] if bank_records else "无"
        print(
            f"{share_code}：合并净值最新 {latest['date']} "
            f"{latest['nav']}；北银理财 {bob_latest}；"
            f"北京银行 {bank_latest}"
        )

    return merged_records

def get_asset_size_wan(share_code):
    """从北银理财净值明细接口读取最新资产净值，并换算为万元。"""

    url = (
        "https://www.beijingbobwealth.com.cn"
        "/bylc-api/product/navlist"
    )

    params = {
        "pageSize": 30,
        "pageNumber": 1,
        "PROD_CODE": share_code,
    }

    headers = {
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Referer": (
            "https://www.beijingbobwealth.com.cn/"
            "xxpl/cpgg/jzgg/index.html"
        ),
        "X-Requested-With": "XMLHttpRequest",
    }

    try:
        response = SESSION.get(
            url,
            params=params,
            headers=headers,
            timeout=30,
        )
        response.raise_for_status()
        result = response.json()
        rows = result.get("data", {}).get("list", [])

        valid_assets = []

        for row in rows:
            product_code = str(
                row.get("PROD_CODE", "")
            ).strip()
            nav_date = str(
                row.get("NAV_DATE", "")
            ).strip()
            asset_value = row.get("ASSET_VAL")

            if product_code != share_code:
                continue

            try:
                asset_number = float(asset_value)
            except (TypeError, ValueError):
                continue

            if asset_number <= 0:
                continue

            valid_assets.append(
                {
                    "date": nav_date,
                    "asset_size_wan": round(
                        asset_number / 10000,
                        2,
                    ),
                }
            )

        if not valid_assets:
            print(f"{share_code}：未取得产品规模")
            return None

        valid_assets.sort(
            key=lambda item: item["date"]
        )
        latest = valid_assets[-1]

        print(
            f"{share_code}：产品规模 "
            f"{latest['asset_size_wan']:,.2f} 万元"
        )

        return {
            "asset_size_wan": latest["asset_size_wan"],
            "asset_date": (
                f"{latest['date'][0:4]}-"
                f"{latest['date'][4:6]}-"
                f"{latest['date'][6:8]}"
                if re.fullmatch(r"\d{8}", latest["date"])
                else latest["date"]
            ),
        }

    except Exception as error:
        print(
            f"{share_code}：产品规模获取失败："
            f"{type(error).__name__}: {error}"
        )
        return None


# ==========================================
# 万收计算
# ==========================================

def calculate_wan_return(
    current_nav,
    previous_nav,
):
    """计算相邻净值点每万元变化。"""

    if previous_nav <= 0:
        return 0.0

    value = (
        current_nav / previous_nav - 1
    ) * 10000

    return round(value, 2)


def calculate_daily_average(
    records,
    days,
):
    """
    按自然日计算7日/14日日均万收。

    以最新净值日为期末。

    例如最新日期为10月28日：
    7日日均使用10月21日或之前最近一次净值
    作为期初净值。

    日均万收 =
    （期末净值 / 期初净值 - 1）
    × 10000 / 自然日数
    """

    if not records:
        return None

    sorted_records = sorted(
        records,
        key=lambda item: item["date"],
    )

    latest = sorted_records[-1]

    try:
        latest_date = date.fromisoformat(
            latest["date"]
        )
    except ValueError:
        return None

    baseline_date = (
        latest_date
        - timedelta(days=days)
    )

    baseline_record = None

    for record in sorted_records:
        try:
            record_date = date.fromisoformat(
                record["date"]
            )
        except ValueError:
            continue

        if record_date <= baseline_date:
            baseline_record = record
        else:
            break

    # 历史不足，不显示假数据
    if baseline_record is None:
        return None

    latest_nav = float(
        latest["nav"]
    )

    baseline_nav = float(
        baseline_record["nav"]
    )

    if baseline_nav <= 0:
        return None

    total_wan_return = (
        latest_nav / baseline_nav - 1
    ) * 10000

    daily_average = (
        total_wan_return / days
    )

    return round(
        daily_average,
        2,
    )


# ==========================================
# 合并历史
# ==========================================

def merge_product_history(
    history,
    share_code,
    api_records,
):
    """合并历史净值并重新计算万收。"""

    current_records = history.setdefault(
        share_code,
        [],
    )

    record_map = {}

    for record in current_records:
        date_value = str(
            record.get("date", "")
        ).strip()

        nav_value = record.get("nav")

        if (
            not date_value
            or nav_value in (None, "")
        ):
            continue

        record_map[date_value] = {
            "date": date_value,
            "nav": float(nav_value),
            "asset_size_wan": record.get(
                "asset_size_wan"
            ),
            "asset_date": record.get(
                "asset_date"
            ),
            "wan_return": float(
                record.get(
                    "wan_return",
                    0,
                )
            ),
        }

    changed = False

    for record in api_records:
        date_value = record["date"]
        nav_value = float(
            record["nav"]
        )

        existing = record_map.get(
            date_value
        )

        if existing is None:
            record_map[date_value] = {
                "date": date_value,
                "nav": nav_value,
                "asset_size_wan": record.get(
                    "asset_size_wan"
                ),
                "asset_date": record.get(
                    "asset_date"
                ),
                "wan_return": 0.0,
            }
            changed = True

        else:
            if existing["nav"] != nav_value:
                existing["nav"] = nav_value
                changed = True

            asset_size_wan = record.get(
                "asset_size_wan"
            )
            if (
                asset_size_wan is not None
                and existing.get("asset_size_wan")
                != asset_size_wan
            ):
                existing["asset_size_wan"] = (
                    asset_size_wan
                )
                existing["asset_date"] = record.get(
                    "asset_date",
                    date_value,
                )
                changed = True

    merged_records = sorted(
        record_map.values(),
        key=lambda item: item["date"],
    )

    for index, record in enumerate(
        merged_records
    ):
        if index == 0:
            continue

        previous_nav = merged_records[
            index - 1
        ]["nav"]

        new_wan_return = (
            calculate_wan_return(
                record["nav"],
                previous_nav,
            )
        )

        if (
            record.get("wan_return")
            != new_wan_return
        ):
            record["wan_return"] = (
                new_wan_return
            )
            changed = True

    history[share_code] = (
        merged_records
    )

    return changed


# ==========================================
# 网页工具
# ==========================================

def escape_html(value):
    """网页特殊字符处理。"""

    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&#39;")
    )


def format_return(value):
    """格式化万收数值及颜色。"""

    if value is None:
        return (
            "neutral",
            "--",
        )

    if value > 0:
        return (
            "positive",
            f"+{value:.2f} 元",
        )

    if value < 0:
        return (
            "negative",
            f"{value:.2f} 元",
        )

    return (
        "neutral",
        "0.00 元",
    )


def create_product_card(
    product,
    records,
):
    """生成单只产品卡片。"""

    if not records:
        return ""

    records = sorted(
        records,
        key=lambda item: item["date"],
    )

    latest_record = records[-1]

    # 单位净值和资产净值可能不同步披露。
    # 资产净值取最近一次有效披露，并与上一次有效披露比较。
    asset_records_by_date = {}

    for record in records:
        asset_size = record.get("asset_size_wan")
        if asset_size is None:
            continue

        asset_date = (
            record.get("asset_date")
            or record["date"]
        )

        asset_records_by_date[asset_date] = {
            "asset_date": asset_date,
            "asset_size_wan": float(asset_size),
        }

    asset_records = sorted(
        asset_records_by_date.values(),
        key=lambda item: item["asset_date"],
    )

    if not asset_records:
        asset_size_text = "--"
        asset_change_text = "暂无资产数据"
        asset_change_class = "neutral"
        asset_date_text = "--"
    else:
        latest_asset_record = asset_records[-1]
        latest_asset_size = latest_asset_record[
            "asset_size_wan"
        ]
        asset_size_text = (
            f"{latest_asset_size:,.2f} 万"
        )
        asset_date_text = latest_asset_record[
            "asset_date"
        ]

        if len(asset_records) < 2:
            asset_change_text = "暂无上期数据"
            asset_change_class = "neutral"
        else:
            previous_asset_record = asset_records[-2]
            asset_change = round(
                latest_asset_size
                - previous_asset_record["asset_size_wan"],
                2,
            )

            if asset_change > 0:
                asset_change_text = (
                    f"↑ 增加 {asset_change:,.2f} 万"
                )
                asset_change_class = "positive"
            elif asset_change < 0:
                asset_change_text = (
                    f"↓ 减少 {abs(asset_change):,.2f} 万"
                )
                asset_change_class = "negative"
            else:
                asset_change_text = "→ 无变化"
                asset_change_class = "neutral"

    wan_return = float(
        latest_record.get(
            "wan_return",
            0,
        )
    )

    avg_7d = (
        calculate_daily_average(
            records,
            7,
        )
    )

    avg_14d = (
        calculate_daily_average(
            records,
            14,
        )
    )

    avg_30d = (
        calculate_daily_average(
            records,
            30,
        )
    )

    (
        return_class,
        return_text,
    ) = format_return(
        wan_return
    )

    (
        avg_7d_class,
        avg_7d_text,
    ) = format_return(
        avg_7d
    )

    (
        avg_14d_class,
        avg_14d_text,
    ) = format_return(
        avg_14d
    )

    (
        avg_30d_class,
        avg_30d_text,
    ) = format_return(
        avg_30d
    )

    image_group = (
        "chengxiang"
        if "诚享" in product["name"]
        else "other"
    )

    return f"""
    <article
      class="card"
      data-image-group="{image_group}">
      <div class="product-name">
        {escape_html(product["name"])}
      </div>

      <div class="product-code">
        份额代码：
        {escape_html(product["share_code"])}
      </div>

      <div class="metrics">

        <div class="metric">
          <div class="label">
            产品规模
          </div>

          <div class="value">
            {asset_size_text}
          </div>
        </div>

        <div class="metric">
          <div class="label">
            规模较上期
          </div>

          <div class="value asset-change-value {asset_change_class}">
            {asset_change_text}
          </div>
        </div>

        <div class="metric">
          <div class="label">
            当日万收
          </div>

          <div class="value {return_class}">
            {return_text}
          </div>
        </div>

        <div class="metric">
          <div class="label">
            7日日均万收
          </div>

          <div class="value {avg_7d_class}">
            {avg_7d_text}
          </div>
        </div>

        <div class="metric">
          <div class="label">
            14日日均万收
          </div>

          <div class="value {avg_14d_class}">
            {avg_14d_text}
          </div>
        </div>

        <div class="metric">
          <div class="label">
            30日日均万收
          </div>

          <div class="value {avg_30d_class}">
            {avg_30d_text}
          </div>
        </div>

      </div>

      <div class="nav-date">
        净值日期：{latest_record["date"]}
        ｜资产日期：{asset_date_text}
      </div>
    </article>
    """


# ==========================================
# 生成净值首页
# ==========================================

def render_index(
    products,
    history,
):
    """生成净值追踪首页。"""

    cards = []
    latest_dates = []

    for product in products:
        code = product[
            "share_code"
        ]

        records = history.get(
            code,
            [],
        )

        if not records:
            continue

        records.sort(
            key=lambda item: item["date"]
        )

        cards.append(
            create_product_card(
                product,
                records,
            )
        )

        latest_dates.append(
            records[-1]["date"]
        )

    if not cards:
        raise RuntimeError(
            "没有可用于生成网页的产品数据"
        )

    overall_date = max(
        latest_dates
    )

    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">

  <meta
    name="viewport"
    content="width=device-width,initial-scale=1"
  >

  <meta
    name="theme-color"
    content="#17365d"
  >

  <title>哪吒攒钱</title>

  <style>
    * {{
      box-sizing: border-box;
    }}

    body {{
      margin: 0;
      background: #f5f7fb;
      color: #1f2937;
      font-family:
        -apple-system,
        BlinkMacSystemFont,
        "PingFang SC",
        "Microsoft YaHei",
        sans-serif;
    }}

    main {{
      max-width: 680px;
      margin: 0 auto;
      padding: 18px 14px 36px;
    }}

    .header {{
      padding: 21px 18px;
      color: white;
      background:
        linear-gradient(
          135deg,
          #17365d,
          #2f75b5
        );
      border-radius: 18px;
    }}

    h1 {{
      margin: 0 0 8px;
      font-size: 24px;
    }}

    .update-time {{
      font-size: 13px;
      opacity: 0.9;
    }}

    .page-nav {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
      margin-top: 14px;
    }}

    .page-nav a {{
      padding: 11px;
      border-radius: 11px;
      text-align: center;
      text-decoration: none;
      font-size: 14px;
      font-weight: 700;
    }}

    .page-nav .current {{
      background: #17365d;
      color: white;
    }}

    .page-nav .new-products {{
      background: white;
      color: #17365d;
      border: 1px solid #dce4ef;
    }}

    .product-list {{
      display: grid;
      gap: 12px;
      margin-top: 14px;
    }}

    .card {{
      padding: 16px;
      background: white;
      border: 1px solid #eef1f5;
      border-radius: 16px;
      box-shadow:
        0 3px 12px
        rgba(15,23,42,0.06);
    }}

    .product-name {{
      margin-bottom: 4px;
      font-size: 17px;
      font-weight: 700;
    }}

    .product-code {{
      color: #6b7280;
      font-size: 12px;
    }}

    .metrics {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
      margin-top: 15px;
    }}

    .metric {{
      padding: 11px;
      background: #f7f9fc;
      border-radius: 12px;
    }}

    .label {{
      margin-bottom: 5px;
      color: #6b7280;
      font-size: 12px;
    }}

    .value {{
      font-size: 20px;
      font-weight: 750;
    }}

    .asset-change-value {{
      font-size: 17px;
      line-height: 1.3;
      overflow-wrap: anywhere;
    }}

    .positive {{
      color: #c62828;
    }}

    .negative {{
      color: #16803c;
    }}

    .neutral {{
      color: #6b7280;
    }}

    .nav-date {{
      margin-top: 11px;
      color: #6b7280;
      font-size: 12px;
    }}

    .notice {{
      margin-top: 15px;
      color: #6b7280;
      font-size: 12px;
      line-height: 1.65;
    }}

    .image-actions {{
      max-width: 680px;
      margin: 0 auto;
      padding: 0 14px 18px;
    }}

    .image-actions {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
    }}

    .image-actions button {{
      width: 100%;
      padding: 13px 8px;
      border: 0;
      border-radius: 12px;
      background: #17365d;
      color: white;
      font-size: 15px;
      font-weight: 700;
      cursor: pointer;
    }}

    .image-actions button:disabled {{
      opacity: 0.65;
      cursor: wait;
    }}

    .capture-copy {{
      position: absolute;
      left: -100000px;
      top: 0;
      width: 652px;
      background: #f5f7fb;
    }}

    @media (max-width: 480px) {{
      .image-actions {{
        grid-template-columns: 1fr;
      }}
    }}

    .image-result {{
      display: none;
      max-width: 680px;
      margin: 0 auto 40px;
      padding: 0 14px;
    }}

    .image-result.show {{
      display: block;
    }}

    .image-result img {{
      width: 100%;
      height: auto;
      border-radius: 12px;
      -webkit-touch-callout: default;
      user-select: auto;
    }}

    .save-tip {{
      margin-bottom: 10px;
      padding: 12px;
      border-radius: 10px;
      background: #fff7df;
      color: #7a4b00;
      text-align: center;
      font-size: 14px;
    }}


    /* 手机长图压缩 */
    .product-list {{ gap: 7px; margin-top: 9px; }}
    .card {{ padding: 10px 11px 22px; border-radius: 14px; }}
    .product-name {{ margin-bottom: 2px; font-size: 16px; }}
    .product-code {{ font-size: 11px; }}
    .metrics {{ gap: 6px; margin-top: 8px; }}
    .metric {{ min-height: 55px; padding: 6px 8px; border-radius: 10px; }}
    .label {{ margin-bottom: 2px; font-size: 11px; }}
    .value {{ font-size: 18px; line-height: 1.18; }}
    .asset-change-value {{ font-size: 15px; line-height: 1.18; }}
    .nav-date {{ margin-top: 7px; font-size: 11px; }}
    .capture-copy {{ background-image: none !important; }}


    /* 页面可见的重复文字水印，不使用 SVG，避免手机 Canvas 安全限制 */
    .page-watermark {{
      position: fixed;
      inset: -80px;
      z-index: 9999;
      display: grid;
      grid-template-columns: repeat(4, minmax(180px, 1fr));
      grid-auto-rows: 130px;
      pointer-events: none;
      user-select: none;
      overflow: hidden;
      transform: rotate(-18deg) scale(1.12);
      transform-origin: center;
    }}
    .page-watermark span {{
      display: flex;
      align-items: center;
      justify-content: center;
      color: rgba(91, 112, 142, 0.095);
      font-size: 16px;
      font-weight: 600;
      white-space: nowrap;
    }}
    @media (max-width: 480px) {{
      .page-watermark {{
        grid-template-columns: repeat(3, minmax(145px, 1fr));
        grid-auto-rows: 115px;
      }}
      .page-watermark span {{ font-size: 14px; }}
    }}


    /* 生成图片专用水印：纯文字 DOM，不使用 SVG，手机端可安全截图 */
    .capture-copy {{ position: fixed !important; overflow: hidden !important; }}
    .capture-watermark-layer {{
      position: absolute;
      inset: 0;
      z-index: 20;
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      grid-auto-rows: 150px;
      pointer-events: none;
      user-select: none;
      overflow: hidden;
    }}
    .capture-watermark-layer span {{
      display: flex;
      align-items: center;
      justify-content: center;
      color: rgba(57, 78, 110, 0.18);
      font-family: "PingFang SC", "Microsoft YaHei", Arial, sans-serif;
      font-size: 19px;
      font-weight: 700;
      white-space: nowrap;
      transform: rotate(-22deg);
    }}
  </style>

  <script
    src="https://cdn.jsdelivr.net/npm/html2canvas@1.4.1/dist/html2canvas.min.js">
  </script>
</head>

<body>
  <div class="page-watermark" aria-hidden="true">
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
    <span>哪吒攒钱 · 仅供研究</span>
  </div>

  <main id="capture-area">

    <section class="header">
      <h1>哪吒攒钱</h1>

      <div class="update-time">
        理财净值追踪页 ｜ 数据日期：
        {overall_date}
      </div>
    </section>

    <nav class="page-nav">

      <a
        class="current"
        href="index.html">
        净值追踪
      </a>

      <a
        class="new-products"
        href="new_products.html">
        新品监测
      </a>

    </nav>

    <section class="product-list">
      {''.join(cards)}
    </section>

    <div class="notice">
      数据来自北京银行公开披露渠道，
      仅用于个人查阅与对照，
      不构成投资建议。
      请以产品管理人正式披露为准。
      “当日万收”为相邻净值点每万元变化；
      “7日/14日/30日日均万收”按自然日计算；
      “产品规模”按资产净值换算为万元。
    </div>

  </main>

  <div class="image-actions">

    <button
      type="button"
      id="make-chengxiang-image"
      onclick="makeGroupImage('chengxiang')">
      生成诚享系列图片
    </button>

    <button
      type="button"
      id="make-other-image"
      onclick="makeGroupImage('other')">
      生成其他品类图片
    </button>

  </div>

  <div
    id="image-result"
    class="image-result">
  </div>

  <script>

    async function makeGroupImage(groupName) {{

      const buttonId =
        groupName === "chengxiang"
          ? "make-chengxiang-image"
          : "make-other-image";

      const groupTitle =
        groupName === "chengxiang"
          ? "诚享系列"
          : "其他品类";

      const button =
        document.getElementById(buttonId);

      const result =
        document.getElementById("image-result");

      if (typeof html2canvas !== "function") {{
        result.classList.add("show");
        result.innerHTML =
          '<div class="save-tip">'
          + '长图组件加载失败，请刷新后重试。'
          + '</div>';
        return;
      }}

      const source =
        document.getElementById("capture-area");

      const captureCopy = source.cloneNode(true);
      captureCopy.removeAttribute("id");
      captureCopy.classList.add("capture-copy");
      const clonedWatermark = captureCopy.querySelector(".page-watermark");
      if (clonedWatermark) clonedWatermark.remove();

      const cards =
        captureCopy.querySelectorAll(
          ".card[data-image-group]"
        );

      let keptCount = 0;

      cards.forEach((card) => {{
        if (
          card.dataset.imageGroup
          !== groupName
        ) {{
          card.remove();
        }} else {{
          keptCount += 1;
        }}
      }});

      if (keptCount === 0) {{
        result.classList.add("show");
        result.innerHTML =
          '<div class="save-tip">'
          + groupTitle
          + '暂无可生成的产品。'
          + '</div>';
        return;
      }}

      const updateTime =
        captureCopy.querySelector(
          ".update-time"
        );

      if (updateTime) {{
        updateTime.innerHTML =
          groupTitle
          + ' ｜ 数据日期：{overall_date}';
      }}

      const pageNav =
        captureCopy.querySelector(
          ".page-nav"
        );

      if (pageNav) {{
        pageNav.remove();
      }}

      document.body.appendChild(captureCopy);

      // 用纯文字 DOM 覆盖整个截图区域，保证保存后的长图带水印。
      const captureWatermark = document.createElement("div");
      captureWatermark.className = "capture-watermark-layer";
      const watermarkCount = Math.max(30, Math.ceil(captureCopy.scrollHeight / 150) * 3);
      for (let i = 0; i < watermarkCount; i += 1) {{
        const watermarkItem = document.createElement("span");
        watermarkItem.textContent = "哪吒攒钱 · 仅供研究";
        captureWatermark.appendChild(watermarkItem);
      }}
      captureCopy.appendChild(captureWatermark);

      button.disabled = true;
      button.textContent = "正在生成…";
      result.classList.remove("show");
      result.innerHTML = "";

      try {{
        const canvas = await html2canvas(
          captureCopy,
          {{
            backgroundColor: "#f5f7fb",
            scale: /Android|iPhone|iPad|iPod|MicroMessenger/i.test(navigator.userAgent) ? 1 : 2,
            useCORS: true,
            allowTaint: false,
            logging: false,
            scrollX: 0,
            scrollY: 0
          }}
        );

        const image =
          document.createElement("img");

        // iPhone Safari / 微信会把部分 SVG 背景判定为不安全。
        // 水印直接画到 Canvas 上，再使用 Blob 输出，避免 toDataURL 的 SecurityError。
        const ctx = canvas.getContext("2d");
        ctx.save();
        // 直接绘制到最终图片，确保手机保存后的图片也包含清晰水印。
        const markScale = Math.max(1, canvas.width / 760);
        ctx.fillStyle = "rgba(57,78,110,0.22)";
        ctx.font = `600 ${{Math.round(28 * markScale)}}px "PingFang SC", "Microsoft YaHei", sans-serif`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        const gapX = Math.round(285 * markScale);
        const gapY = Math.round(175 * markScale);
        let row = 0;
        for (let y = Math.round(70 * markScale); y < canvas.height + gapY; y += gapY) {{
          const offsetX = row % 2 === 0 ? 0 : Math.round(gapX / 2);
          for (let x = Math.round(80 * markScale) - offsetX; x < canvas.width + gapX; x += gapX) {{
            ctx.save();
            ctx.translate(x, y);
            ctx.rotate(-22 * Math.PI / 180);
            ctx.fillText("哪吒攒钱 · 仅供研究", 0, 0);
            ctx.restore();
          }}
          row += 1;
        }}

        // 再加一条底部来源标识，避免长图被局部裁剪后完全丢失来源。
        ctx.save();
        ctx.fillStyle = "rgba(57,78,110,0.42)";
        ctx.font = `600 ${{Math.round(18 * markScale)}}px "PingFang SC", "Microsoft YaHei", sans-serif`;
        ctx.textAlign = "right";
        ctx.fillText("哪吒攒钱整理", canvas.width - Math.round(18 * markScale), canvas.height - Math.round(18 * markScale));
        ctx.restore();
        ctx.restore();

        const blob = await new Promise((resolve, reject) => {{
          canvas.toBlob(
            (value) => value ? resolve(value) : reject(new Error("图片导出失败")),
            "image/jpeg",
            0.92
          );
        }});
        image.src = URL.createObjectURL(blob);
        image.alt =
          "哪吒攒钱" + groupTitle + "净值图片";

        const tip =
          document.createElement("div");

        tip.className = "save-tip";
        tip.textContent =
          groupTitle
          + "图片已生成，长按下方图片保存";

        result.appendChild(tip);
        result.appendChild(image);
        result.classList.add("show");

        result.scrollIntoView(
          {{
            behavior: "smooth",
            block: "start"
          }}
        );

      }} catch (error) {{
        result.classList.add("show");
        result.innerHTML =
          '<div class="save-tip">'
          + groupTitle
          + '图片生成失败：' + (error && error.message ? error.message : '请刷新后重试。')
          + '</div>';
      }} finally {{
        captureCopy.remove();
        button.disabled = false;
        button.textContent =
          groupName === "chengxiang"
            ? "重新生成诚享系列图片"
            : "重新生成其他品类图片";
      }}
    }}

  </script>

</body>
</html>
"""

    INDEX_FILE.write_text(
        html,
        encoding="utf-8",
    )


# ==========================================
# 主程序
# ==========================================

def main():

    products = load_products()
    history = load_history()

    prepare_session()

    success_count = 0
    updated_count = 0

    for product in products:

        name = product["name"]
        code = product["share_code"]

        print(
            f"开始检查："
            f"{name} / {code}"
        )

        try:

            api_records = (
                get_nav_records(
                    code
                )
            )

        except Exception as error:

            print(
                f"{name}检查失败："
                f"{type(error).__name__}: "
                f"{error}"
            )

            continue

        if not api_records:

            print(
                f"{name}未取得有效净值"
            )

            continue

        success_count += 1

        asset_info = get_asset_size_wan(
            code
        )

        if asset_info is not None:
            latest_asset_date = asset_info["asset_date"]
            target_record = None

            for record in api_records:
                if record["date"] == latest_asset_date:
                    target_record = record
                    break

            if target_record is None:
                target_record = api_records[-1]

            target_record["asset_size_wan"] = (
                asset_info["asset_size_wan"]
            )
            target_record["asset_date"] = (
                latest_asset_date
            )

        changed = (
            merge_product_history(
                history,
                code,
                api_records,
            )
        )

        latest_record = (
            api_records[-1]
        )
        if changed:

            updated_count += 1

            print(
                f"{name}已新增或修正："
                f"{latest_record['date']} "
                f"{latest_record['nav']}"
            )

        else:

            print(
                f"{name}暂无新净值"
            )


    if success_count == 0:

        raise RuntimeError(
            "所有产品均未成功取得"
            "北京银行真实净值，"
            "本次不更新网页"
        )


    HISTORY_FILE.write_text(
        json.dumps(
            history,
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


    render_index(
        products,
        history,
    )


    print(
        f"执行完成："
        f"成功检查{success_count}只，"
        f"新增或修正{updated_count}只"
    )


if __name__ == "__main__":
    main()
