import os
import json
import datetime
import requests
from google import genai
from google.genai import types

CONFIG_FILE = "radar_config.json"
FEED_FILE = "radar_feed.json"

def load_json(path, default):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default

def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def send_push_notification(message_text):
    """支援 Telegram Bot 或 Webhook 推播（有設環境變數才發送）"""
    tg_token = os.environ.get("TELEGRAM_BOT_TOKEN")
    tg_chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if tg_token and tg_chat_id:
        url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        requests.post(url, json={"chat_id": tg_chat_id, "text": message_text, "disable_web_page_preview": True}, timeout=15)

    webhook_url = os.environ.get("NOTIFY_WEBHOOK_URL")
    if webhook_url:
        requests.post(webhook_url, json={"text": message_text}, timeout=15)

def main():
    config = load_json(CONFIG_FILE, {"topics": []})
    active_topics = [t for t in config.get("topics", []) if t.get("enabled", True)]
    if not active_topics:
        print("沒有啟用的關注主題，結束執行。")
        return

    old_feed = load_json(FEED_FILE, {"topics": [], "seen_urls": []})
    seen_urls = set(old_feed.get("seen_urls", []))

    # 計算今天與 7 天前的日期
    tz_tw = datetime.timezone(datetime.timedelta(hours=8))
    today = datetime.datetime.now(tz_tw).date()
    seven_days_ago = today - datetime.timedelta(days=7)
    date_range_str = f"{seven_days_ago.isoformat()} 至 {today.isoformat()}"

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])

    new_items_count = 0
    updated_topics = []
    push_lines = [f"📡 知識雷達 · 近7日新知 ({date_range_str})\n"]

    for topic in active_topics:
        topic_name = topic["name"]
        prompt = f"""
請使用 Google 搜尋，找出「{topic_name}」在過去 7 天內（{date_range_str}）最新發布的台灣繁體中文新聞、技術文章或 YouTube 影片。
嚴格規則：
1. 只能挑選發布日期落在 {date_range_str} 之間的真實網頁或 YouTube 連結。
2. 如果過去 7 天內沒有真正的新內容，請回傳空陣列 []，絕對不要編造網址或拿舊文章充數。
3. 最多挑選 3 則最值得看的內容。
4. 請只輸出純 JSON 陣列，格式如下：
[
  {{
    "title": "文章或影片標題",
    "url": "完整網址",
    "summary": "一句話重點摘要（40字以內）",
    "publishedDate": "YYYY-MM-DD"
  }}
]
"""
        try:
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=types.GenerateContentConfig(
                    tools=[{"google_search": {}}],
                    temperature=0.1,
                ),
            )
            raw_text = response.text.strip()
            if raw_text.startswith("```"):
                raw_text = raw_text.strip("`").replace("json", "", 1).strip()
            found_list = json.loads(raw_text)
        except Exception as e:
            print(f"搜尋主題 [{topic_name}] 失敗: {e}")
            found_list = []

        # 過濾掉過去已經推播過的舊網址
        fresh_links = []
        for idx, item in enumerate(found_list):
            url = (item.get("url") or "").strip()
            title = (item.get("title") or "").strip()
            if not url or not title or url in seen_urls:
                continue
            seen_urls.add(url)
            new_items_count += 1
            fresh_links.append({
                "id": f"rl-{int(datetime.datetime.now().timestamp())}-{idx}",
                "title": title,
                "url": url,
                "summary": item.get("summary", ""),
                "publishedDate": item.get("publishedDate", today.isoformat())
            })

        # 若本週有抓到新連結就用新的；若沒有，保留該主題原本的舊連結供網頁查看
        prev_topic = next((t for t in old_feed.get("topics", []) if t.get("id") == topic["id"]), None)
        display_links = fresh_links if fresh_links else (prev_topic.get("links", []) if prev_topic else [])

        updated_topics.append({
            "id": topic["id"],
            "name": topic_name,
            "enabled": True,
            "links": display_links
        })

        if fresh_links:
            push_lines.append(f"🎯 【{topic_name}】")
            for fl in fresh_links:
                push_lines.append(f"• {fl['title']}\n  {fl['url']}")
            push_lines.append("")

    # 關鍵判斷：若過去 7 天完全沒有抓到任何新內容，直接結束、不發推播
    if new_items_count == 0:
        print("過去 7 天沒有抓到任何新內容，略過推播通知。")
        return

    feed_payload = {
        "updatedAt": datetime.datetime.now(tz_tw).isoformat(),
        "dateRange": date_range_str,
        "newCount": new_items_count,
        "topics": updated_topics,
        "seen_urls": list(seen_urls)[-500:]
    }
    save_json(FEED_FILE, feed_payload)
    send_push_notification("\n".join(push_lines))
    print(f"成功更新 {new_items_count} 則新知並完成推播！")

if __name__ == "__main__":
    main()