"""Chinese translator defaulting to Google Gemini API with Google Translate fallback."""
from __future__ import annotations

import ipaddress
from pathlib import Path
import threading
import time
import json
import os
import re
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import requests

from .models import JavMetadata

DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
DEFAULT_SAKURA_MODEL = "Sakura-GalTransl-14B-v3.8"
DEPRECATED_GEMINI_PREFIXES = ("gemini-2.5", "gemini-2.0", "gemini-1.5", "gemini-1.0")
SAKURA_V3_SYSTEM_PROMPT = (
    "你是一个视觉小说翻译模型，可以通顺地使用给定的术语表以指定的风格将日文翻译成简体中文，"
    "并联系上下文正确使用人称代词，注意不要混淆使役态和被动态的主语和宾语，"
    "不要擅自添加原文中没有的特殊符号，也不要擅自增加或减少换行。"
)
SAKURA_BUILTIN_GLOSSARY: List[Tuple[str, str, str]] = [
    ("口が裂けても言えません", "打死也不能说", "惯用语"),
    ("口が裂けても", "打死也", "惯用语"),
    ("固定バイブ", "固定震动棒", ""),
    ("デカチン", "大肉棒", ""),
    ("巨根", "巨根", ""),
    ("膣イキ", "阴道高潮", ""),
    ("中イキ", "阴道内高潮", ""),
    ("クリイキ", "阴蒂高潮", ""),
    ("足ガク", "腿软发抖", ""),
    ("腰砕け", "腿软无力", ""),
    ("エビ反り", "弓背挺腰", ""),
    ("痙攣", "痉挛", ""),
    ("生中出し", "无套中出", ""),
    ("中出し", "中出", ""),
    ("アクメ", "高潮", ""),
    ("絶頂", "绝顶", ""),
    ("イキ狂う", "高潮到发狂", ""),
    ("イキまくり", "连续高潮", ""),
    ("理性崩壊", "理智崩溃", ""),
    ("潮吹き", "潮吹", ""),
    ("パイズリ", "乳交", ""),
    ("フェラチオ", "口交", ""),
    ("フェラ", "口交", ""),
    ("イラマチオ", "深喉口交", ""),
    ("クンニ", "舔阴", ""),
    ("手コキ", "手交", ""),
    ("足コキ", "足交", ""),
    ("素股", "素股摩擦", ""),
    ("顔射", "颜射", ""),
    ("口内射精", "口爆", ""),
    ("ごっくん", "吞精", ""),
    ("ぶっかけ", "颜射", ""),
    ("ハメ撮り", "自拍性爱", ""),
    ("NTR", "NTR", ""),
    ("美熟女", "美熟女", ""),
    ("熟女", "熟女", ""),
    ("人妻", "人妻", ""),
    ("巨乳", "巨乳", ""),
    ("爆乳", "爆乳", ""),
    ("美乳", "美乳", ""),
    ("スレンダー", "苗条", ""),
    ("パイパン", "白虎", ""),
    ("女子校生", "女高中生", ""),
    ("お姉さん", "大姐姐", ""),
    ("筆おろし", "破处", ""),
    ("童貞", "处男", ""),
    ("絶倫", "精力旺盛", ""),
    ("媚薬", "催情药", ""),
    ("キメセク", "嗑药性爱", ""),
    ("拘束", "束缚", ""),
    ("調教", "调教", ""),
    ("輪姦", "轮奸", ""),
    ("乱交", "群交", ""),
    ("アナルセックス", "肛交", ""),
    ("アナルファック", "肛交", ""),
    ("アナルFUCK", "肛交", ""),
    ("アナル", "肛门", ""),
    ("騎乗位", "骑乘位", ""),
    ("立ちバック", "站立后入", ""),
    ("バック", "后入", ""),
    ("正常位", "传教士体位", ""),
    ("種付けプレス", "压榨内射", ""),
    ("ローター", "跳蛋", ""),
    ("電マ", "电动按摩棒", ""),
    ("バイブ", "震动棒", ""),
    ("ディルド", "假阳具", ""),
    ("オナニー", "自慰", ""),
    ("手マン", "指交", ""),
    ("痴漢", "痴汉骚扰", ""),
    ("相部屋", "合住一间房", ""),
    ("義父", "公公", ""),
    ("義母", "继母", ""),
    ("義姉", "嫂子", ""),
    ("幼馴染", "青梅竹马", ""),
    ("悪友", "损友", ""),
    ("AV DEBUT", "AV出道", ""),
    ("AVデビュー", "AV出道", ""),
    ("専属", "专属", ""),
    ("完全主観", "完全第一视角", ""),
    ("ドキュメント", "纪录片", ""),
    ("エステティシャン", "美容师", ""),
    ("ボンデッド", "束缚", ""),
    ("レ○プ", "强奸", ""),
    ("レ●プ", "强奸", ""),
    ("レ×プ", "强奸", ""),
    ("強●", "强制", ""),
    ("強○", "强制", ""),
    ("輪●", "轮奸", ""),
    ("輪○", "轮奸", ""),
    ("犯●", "侵犯", ""),
    ("犯○", "侵犯", ""),
    ("痴●", "痴汉", ""),
    ("痴○", "痴汉", ""),
    ("催●", "催眠", ""),
    ("催○", "催眠", ""),
    ("奴●", "奴隶", ""),
    ("奴○", "奴隶", ""),
    ("P●A", "PTA", ""),
    ("P○A", "PTA", ""),
    ("泥●", "泥醉", ""),
    ("泥○", "泥醉", ""),
    ("昏●", "昏睡", ""),
    ("昏○", "昏睡", ""),
    ("夜●", "夜袭", ""),
    ("夜○", "夜袭", ""),
    ("陵●", "凌辱", ""),
    ("陵○", "凌辱", ""),
    ("凌●", "凌辱", ""),
    ("凌○", "凌辱", ""),
    ("女○学生", "女学生", ""),
    ("女●学生", "女学生", ""),
    ("女子○生", "女高中生", ""),
    ("女子●生", "女高中生", ""),
    ("近親相●", "近亲相奸", ""),
    ("近親相○", "近亲相奸", ""),
    ("サイレント", "无声", ""),
    ("キャスト", "阵容", ""),
    ("しまぱん", "条纹内裤", ""),
    ("ダッチワイフ", "充气娃娃", ""),
    ("楓ふうあ", "枫富爱", "女优名"),
    ("楓カレン", "枫花怜", "女优名"),
    ("輝月あんり", "辉月杏里", "女优名"),
    ("ひなたまりん", "日向真凛", "女优名"),
    ("まろん", "玛隆", ""),
    ("こなん", "小南", ""),
    ("問題作品", "争议话题大作", ""),
    ("問題作", "争议大作", ""),
    ("ギリモザ", "极薄马赛克", ""),
    ("プレステージ", "Prestige", "厂商"),
    ("なまなかだし", "无套中出", ""),
    ("あいだゆあ", "爱田由", "女优名"),
    ("涼森れむ", "凉森玲梦", "女优名"),
    ("芽森しずく", "芽森雫", "女优名"),
    ("羽生アリサ", "羽生亚里沙", "女优名"),
    ("羽生ありさ", "羽生亚里沙", "女优名"),
    ("明日葉みつは", "明日叶三叶", "女优名"),
    ("小宵こなん", "小宵虎南", "女优名"),
    ("葵いぶき", "葵伊吹", "女优名"),
    ("美乃すずめ", "美乃雀", "女优名"),
    ("うんぱい", "Unpai", "女优名"),
    ("一ノ瀬アメリ", "一之濑亚美莉", "女优名"),
    ("夏希まろん", "夏希栗", "女优名"),
    ("水咲ローラ", "水咲萝拉", "女优名"),
    ("愛乃なみ", "爱乃娜美", "女优名"),
    ("設楽ゆうひ", "设乐夕日", "女优名"),
    ("朝日奈るみな", "朝日奈留美奈", "女优名"),
    ("天音まひな", "天音真比奈", "女优名"),
    ("さくらゆら", "樱由罗", "女优名"),
    ("月野江すい", "月野江翠", "女优名"),
    ("女神ジュン", "女神纯", "女优名"),
    ("みなと羽琉", "凑羽琉", "女优名"),
    ("美ノ嶋めぐり", "美之岛惠理", "女优名"),
    ("柚月ひまわり", "柚月向日葵", "女优名"),
    ("藤咲エレン", "藤咲艾伦", "女优名"),
]

BUILTIN_ACTRESS_ZH: Dict[str, str] = {
    src: dst for src, dst, note in SAKURA_BUILTIN_GLOSSARY if note == "女优名"
}
# 仅精确匹配演员名，不放入标题子串术语表以免误伤日文「巡り」
BUILTIN_ACTRESS_ZH["めぐり"] = "藤浦惠"

_AI_REFUSAL_RE = re.compile(
    r"(?:抱歉.{0,12}(?:无法|不能).{0,12}(?:翻译|完成|处理|生成)"
    r"|我无法(?:完成此)?翻译"
    r"|根据安全准则"
    r"|内容安全政策"
    r"|违反.{0,12}(?:政策|准则|规定)"
    r"|不能生成或处理.{0,20}(?:色情|露骨|成人)"
    r"|I(?:'m| am)\s+sorry,?\s+I\s+cannot"
    r"|I\s+cannot\s+translate"
    r"|cannot\s+fulfill\s+this\s+request"
    r"|As\s+an\s+AI\b"
    r"|safety\s+guidelines"
    r"|explicit\s+sexual\s+content)",
    re.IGNORECASE,
)


def is_ai_refusal(text: str) -> bool:
    """Return True if model output is an LLM safety refusal rather than a translation."""
    raw = (text or "").strip()
    return bool(raw and _AI_REFUSAL_RE.search(raw))

TRAD_TO_SIMP = str.maketrans({'愛': '爱', '罷': '罢', '備': '备', '邊': '边', '變': '变', '標': '标', '表': '表', '別': '别', '併': '并', '補': '补', '參': '参', '倉': '仓', '殘': '残', '層': '层', '產': '产', '長': '长', '場': '场', '車': '车', '徹': '彻', '塵': '尘', '稱': '称', '懲': '惩', '持': '持', '遲': '迟', '齒': '齿', '蟲': '虫', '衝': '冲', '處': '处', '觸': '触', '傳': '传', '創': '创', '純': '纯', '詞': '词', '從': '从', '叢': '丛', '錯': '错', '達': '达', '帶': '带', '單': '单', '擔': '担', '當': '当', '黨': '党', '導': '导', '道': '道', '得': '得', '燈': '灯', '鄧': '邓', '敵': '敌', '點': '点', '電': '电', '調': '调', '頂': '顶', '訂': '订', '動': '动', '獨': '独', '讀': '读', '斷': '断', '對': '对', '隊': '队', '惡': '恶', '發': '发', '髮': '发', '罰': '罚', '繁': '繁', '範': '范', '飯': '饭', '訪': '访', '飛': '飞', '費': '费', '紛': '纷', '奮': '奋', '風': '风', '豐': '丰', '鋒': '锋', '逢': '逢', '復': '复', '複': '复', '婦': '妇', '該': '该', '蓋': '盖', '概': '概', '乾': '干', '趕': '赶', '幹': '干', '鋼': '钢', '剛': '刚', '綱': '纲', '個': '个', '給': '给', '構': '构', '購': '购', '夠': '够', '顧': '顾', '掛': '挂', '關': '关', '觀': '观', '館': '馆', '慣': '惯', '廣': '广', '規': '规', '歸': '归', '軌': '轨', '國': '国', '過': '过', '還': '还', '漢': '汉', '號': '号', '核': '核', '賀': '贺', '紅': '红', '後': '后', '護': '护', '華': '华', '畫': '画', '話': '话', '懷': '怀', '壞': '坏', '歡': '欢', '環': '环', '換': '换', '黃': '黄', '會': '会', '毀': '毁', '匯': '汇', '繪': '绘', '獲': '获', '貨': '货', '機': '机', '積': '积', '擊': '击', '激': '激', '級': '级', '極': '极', '幾': '几', '紀': '纪', '記': '记', '繼': '继', '價': '价', '駕': '驾', '堅': '坚', '監': '监', '減': '减', '檢': '检', '簡': '简', '見': '见', '劍': '剑', '將': '将', '講': '讲', '獎': '奖', '較': '较', '階': '阶', '節': '节', '潔': '洁', '結': '结', '解': '解', '進': '进', '盡': '尽', '緊': '紧', '經': '经', '驚': '惊', '競': '竞', '鏡': '镜', '淨': '净', '舊': '旧', '舉': '举', '劇': '剧', '據': '据', '距': '距', '開': '开', '課': '课', '庫': '库', '誇': '夸', '塊': '块', '寬': '宽', '況': '况', '礦': '矿', '虧': '亏', '擴': '扩', '來': '来', '賴': '赖', '藍': '蓝', '覽': '览', '欄': '栏', '蘭': '兰', '爛': '烂', '勞': '劳', '樂': '乐', '類': '类', '離': '离', '禮': '礼', '裏': '里', '裡': '里', '歷': '历', '麗': '丽', '聯': '联', '憐': '怜', '練': '练', '煉': '炼', '涼': '凉', '兩': '两', '亮': '亮', '療': '疗', '烈': '烈', '鄰': '邻', '領': '领', '劉': '刘', '龍': '龙', '樓': '楼', '盧': '卢', '蘆': '芦', '魯': '鲁', '陸': '陆', '錄': '录', '慮': '虑', '綠': '绿', '論': '论', '羅': '罗', '媽': '妈', '馬': '马', '碼': '码', '買': '买', '賣': '卖', '麥': '麦', '滿': '满', '毛': '毛', '麼': '么', '沒': '没', '門': '门', '們': '们', '夢': '梦', '謎': '谜', '密': '密', '秘': '秘', '麵': '面', '滅': '灭', '敏': '敏', '摸': '摸', '魔': '魔', '默': '默', '哪': '哪', '內': '内', '難': '难', '腦': '脑', '鬧': '闹', '熱': '热', '認': '认', '榮': '荣', '軟': '软', '銳': '锐', '賽': '赛', '掃': '扫', '殺': '杀', '紗': '纱', '傷': '伤', '商': '商', '賞': '赏', '設': '设', '涉': '涉', '審': '审', '聲': '声', '勝': '胜', '師': '师', '時': '时', '實': '实', '識': '识', '適': '适', '釋': '释', '獸': '兽', '書': '书', '輸': '输', '屬': '属', '術': '术', '樹': '树', '數': '数', '雙': '双', '誰': '谁', '稅': '税', '順': '顺', '說': '说', '碩': '硕', '絲': '丝', '鬆': '松', '蘇': '苏', '訴': '诉', '肅': '肃', '雖': '虽', '隨': '随', '歲': '岁', '孫': '孙', '損': '损', '縮': '缩', '鎖': '锁', '檯': '台', '態': '态', '湯': '汤', '糖': '糖', '討': '讨', '騰': '腾', '體': '体', '條': '条', '貼': '贴', '鐵': '铁', '廳': '厅', '聽': '听', '題': '题', '統': '统', '頭': '头', '圖': '图', '塗': '涂', '團': '团', '脫': '脱', '萬': '万', '網': '网', '衛': '卫', '為': '为', '違': '违', '維': '维', '偉': '伟', '偽': '伪', '溫': '温', '聞': '闻', '烏': '乌', '無': '无', '吳': '吴', '務': '务', '誤': '误', '犧': '牺', '習': '习', '襲': '袭', '戲': '戏', '係': '系', '狹': '狭', '鮮': '鲜', '纖': '纤', '顯': '显', '險': '险', '現': '现', '獻': '献', '縣': '县', '線': '线', '鄉': '乡', '響': '响', '項': '项', '銷': '销', '曉': '晓', '協': '协', '寫': '写', '謝': '谢', '興': '兴', '選': '选', '學': '学', '尋': '寻', '訊': '讯', '壓': '压', '亞': '亚', '煙': '烟', '嚴': '严', '顏': '颜', '演': '演', '驗': '验', '厭': '厌', '揚': '扬', '陽': '阳', '楊': '杨', '養': '养', '樣': '样', '腰': '腰', '搖': '摇', '遙': '遥', '藥': '药', '爺': '爷', '業': '业', '葉': '叶', '頁': '页', '醫': '医', '儀': '仪', '遺': '遗', '義': '义', '議': '议', '藝': '艺', '異': '异', '億': '亿', '陰': '阴', '銀': '银', '飲': '饮', '應': '应', '嬰': '婴', '鷹': '鹰', '迎': '迎', '營': '营', '影': '影', '硬': '硬', '擁': '拥', '優': '优', '憂': '忧', '郵': '邮', '猶': '犹', '遊': '游', '魚': '鱼', '漁': '渔', '娛': '娱', '與': '与', '語': '语', '獄': '狱', '預': '预', '元': '元', '園': '园', '員': '员', '圓': '圆', '援': '援', '遠': '远', '願': '愿', '約': '约', '躍': '跃', '雲': '云', '運': '运', '雜': '杂', '災': '灾', '載': '载', '暫': '暂', '贊': '赞', '髒': '脏', '責': '责', '擇': '择', '澤': '泽', '增': '增', '贈': '赠', '紮': '扎', '戰': '战', '張': '张', '漲': '涨', '賬': '账', '這': '这', '真': '真', '針': '针', '診': '诊', '鎮': '镇', '陣': '阵', '爭': '争', '徵': '征', '整': '整', '證': '证', '鄭': '郑', '織': '织', '職': '职', '執': '执', '紙': '纸', '製': '制', '質': '质', '終': '终', '鐘': '钟', '種': '种', '眾': '众', '週': '周', '晝': '昼', '豬': '猪', '著': '着', '註': '注', '駐': '驻', '專': '专', '磚': '砖', '轉': '转', '賺': '赚', '裝': '装', '狀': '状', '準': '准', '資': '资', '總': '总', '縱': '纵', '組': '组', '嘴': '嘴', '罪': '罪', '尊': '尊', '脅': '胁', '讓': '让', '勢': '势', '氣': '气', '褲': '裤', '姊': '姐', '櫻': '樱', '絕': '绝', '強': '强', '滝': '泷', '楓': '枫', '鈴': '铃', '恥': '耻', '楽': '乐', '渋': '涩', '姦': '奸', '瀨': '濑', '瀬': '濑', '輝': '辉', '緖': '绪', '緒': '绪', '恵': '惠', '沢': '泽', '浜': '滨', '広': '广', '転': '转', '売': '卖', '読': '读', '駅': '站', '満': '满', '実': '实', '変': '变', '観': '观', '覚': '觉', '挙': '举', '帰': '归', '経': '经', '継': '继', '厳': '严', '黒': '黑', '権': '权', '験': '验', '県': '县', '険': '险', '検': '检', '済': '济', '砕': '碎', '歳': '岁', '斎': '斋', '剤': '剂', '桜': '樱', '雑': '杂', '児': '儿', '舎': '舍', '釈': '释', '収': '收', '従': '从', '獣': '兽', '縦': '纵', '粛': '肃', '処': '处', '奨': '奖', '焼': '烧', '証': '证', '剰': '剩', '嬢': '娘', '浄': '净', '畳': '叠', '縄': '绳', '譲': '让', '醸': '酿', '触': '触', '図': '图', '酔': '醉', '随': '随', '髄': '髓', '数': '数', '斉': '齐', '摂': '摄', '専': '专', '戦': '战', '繊': '纤', '銭': '钱', '捜': '搜', '挿': '插', '総': '总', '聡': '聪', '荘': '庄', '騒': '骚', '増': '增', '蔵': '藏', '臓': '脏', '続': '续', '対': '对', '帯': '带', '択': '择', '単': '单', '団': '团', '弾': '弹', '遅': '迟', '昼': '昼', '庁': '厅', '聴': '听', '鎮': '镇', '鉄': '铁', '伝': '传', '闘': '斗', '独': '独', '悩': '恼', '脳': '脑', '廃': '废', '発': '发', '髪': '发', '抜': '拔', '閥': '阀', '払': '拂', '仏': '佛', '並': '并', '舗': '铺', '宝': '宝', '豊': '丰', '毎': '每', '訳': '译', '誉': '誉', '揺': '摇', '頼': '赖', '乱': '乱', '覧': '览', '竜': '龙', '両': '两', '猟': '猎', '緑': '绿', '涙': '泪', '塁': '垒', '励': '励', '礼': '礼', '隷': '隶', '霊': '灵', '齢': '龄', '暦': '历', '歴': '历', '恋': '恋', '錬': '炼', '炉': '炉', '労': '劳', '楼': '楼', '録': '录', '湾': '湾'})


def to_simplified(text: str) -> str:
    if not text:
        return ""
    return text.replace("\ufffd", "").translate(TRAD_TO_SIMP)


def _normalize_gemini_model(model: str) -> str:
    m = (model or "").strip()
    if not m:
        return DEFAULT_GEMINI_MODEL
    low = m.lower()
    if any(low.startswith(p) for p in DEPRECATED_GEMINI_PREFIXES) or not low.startswith("gemini-"):
        return DEFAULT_GEMINI_MODEL
    return m


def _is_private_or_local_url(url: str) -> bool:
    """Return True if url points to localhost, .local/.lan hostnames, or a private/loopback IP."""
    raw = (url or "").strip()
    if not raw:
        return False
    if "://" not in raw:
        raw = f"http://{raw}"
    try:
        host = (urllib.parse.urlparse(raw).hostname or "").strip().lower().rstrip(".")
    except Exception:
        return False
    if not host:
        return False
    if host == "localhost" or host.endswith(".local") or host.endswith(".lan"):
        return True
    try:
        ip = ipaddress.ip_address(host)
        return bool(ip.is_private or ip.is_loopback or ip.is_link_local)
    except ValueError:
        return False


def _build_sakura_chat_url(base_url: str) -> str:
    """Normalize Sakura/llama.cpp base URL to the /v1/chat/completions endpoint."""
    base = (base_url or "").strip().rstrip("/")
    if not base:
        return ""
    if base.endswith("/chat/completions"):
        return base
    if base.endswith("/v1"):
        return f"{base}/chat/completions"
    return f"{base}/v1/chat/completions"


def parse_custom_glossary(raw: str) -> List[Tuple[str, str, str]]:
    """Parse multiline Sakura glossary entries in `src->dst #note` or `src=dst #note` format."""
    entries: List[Tuple[str, str, str]] = []
    if not raw or not raw.strip():
        return entries
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        note = ""
        if "#" in line:
            head, tail = line.split("#", 1)
            line = head.strip()
            note = tail.strip()
        if "->" in line:
            src, dst = line.split("->", 1)
        elif "=" in line:
            src, dst = line.split("=", 1)
        else:
            continue
        src_clean = src.strip()
        dst_clean = dst.strip()
        if src_clean and dst_clean:
            entries.append((src_clean, dst_clean, note))
    return entries


def _apply_actress_name_fallback(text: str, extra_glossary: Optional[List[Tuple[str, str, str]]]) -> str:
    """Replace any lingering untranslated Japanese actress names if present verbatim in model output."""
    if not text or not extra_glossary:
        return text
    out = text
    for orig, zh, _ in sorted(extra_glossary, key=lambda x: len(x[0]), reverse=True):
        if not orig or not zh:
            continue
        if orig in out:
            out = out.replace(orig, zh)
        orig_simp = to_simplified(orig)
        if orig_simp and orig_simp != orig and orig_simp in out:
            out = out.replace(orig_simp, zh)
    return out


_MASKED_ARTIFACT_REPLACEMENTS: Tuple[Tuple[str, str], ...] = (
    ("強●", "强奸"),
    ("強○", "强奸"),
    ("強×", "强奸"),
    ("强●", "强奸"),
    ("强○", "强奸"),
    ("强×", "强奸"),
    ("輪●", "轮奸"),
    ("輪○", "轮奸"),
    ("轮●", "轮奸"),
    ("轮○", "轮奸"),
    ("犯●", "侵犯"),
    ("犯○", "侵犯"),
    ("痴●", "痴汉"),
    ("痴○", "痴汉"),
    ("催●", "催眠"),
    ("催○", "催眠"),
    ("奴●", "奴隶"),
    ("奴○", "奴隶"),
    ("P●A", "PTA"),
    ("P○A", "PTA"),
    ("泥●", "泥醉"),
    ("泥○", "泥醉"),
    ("昏●", "昏睡"),
    ("昏○", "昏睡"),
    ("夜●", "夜袭"),
    ("夜○", "夜袭"),
    ("陵●", "凌辱"),
    ("陵○", "凌辱"),
    ("凌●", "凌辱"),
    ("凌○", "凌辱"),
    ("兔女●", "兔女郎"),
    ("兔女○", "兔女郎"),
    ("女○学生", "女学生"),
    ("女●学生", "女学生"),
    ("女子○生", "女高中生"),
    ("女子●生", "女高中生"),
    ("奴隶●", "奴隶"),
    ("奴隶○", "奴隶"),
    ("近親相●", "近亲相奸"),
    ("近親相○", "近亲相奸"),
    ("近亲相●", "近亲相奸"),
    ("近亲相○", "近亲相奸"),
    ("ダッチワイフ", "充气娃娃"),
    ("なまなかだし", "无套中出"),
    ("プレステージ", "Prestige"),
    ("あいだゆあ", "爱田由"),
)


def _clean_sakura_masked_artifacts(text: str) -> str:
    """Clean censored symbol artifacts echoed verbatim by the model from DMM titles."""
    if not text:
        return text
    out = text
    for bad, good in _MASKED_ARTIFACT_REPLACEMENTS:
        if bad in out:
            out = out.replace(bad, good)
    return out


_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_CJK_OR_KANA_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
_LINGERING_KANA_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]{2,}")
_REPEAT_DEGEN_RE = re.compile(r"([^\s，。！？、,.!?]{3,20})(?:[\s，,、]*\1){2,}")


def _is_pure_english_text(text: str) -> bool:
    """Return True if text has no CJK/kana characters and at least two >=2-letter English words."""
    raw = (text or "").strip()
    if not raw or _CJK_OR_KANA_RE.search(raw):
        return False
    return len(re.findall(r"[A-Za-z]{2,}", raw)) >= 2


def _fix_actress_romaji_tail(
    text: str,
    extra_glossary: Optional[List[Tuple[str, str, str]]],
) -> str:
    """Replace half-translated actress names like 纱仓mana with the full Simplified Chinese name."""
    if not text or not extra_glossary:
        return text
    out = text
    for orig, zh, _ in sorted(extra_glossary, key=lambda x: len(x[0]), reverse=True):
        m = re.match(r"^([\u4e00-\u9fff]{1,3})[\u3040-\u30ff]{2,}$", (orig or "").strip())
        if not m:
            continue
        prefix_zh = to_simplified(m.group(1))
        zh_clean = to_simplified((zh or "").strip())
        if prefix_zh and zh_clean.startswith(prefix_zh) and len(zh_clean) > len(prefix_zh):
            out = re.sub(rf"{re.escape(prefix_zh)}[A-Za-z]{{2,}}\b", zh_clean, out)
    return out


def _collapse_repeated_phrases(text: str) -> str:
    """Collapse 4-20 char non-punctuation phrases repeated >=3 times consecutively."""
    if not text:
        return text
    return re.sub(r"([^\s，。！？、,.!?]{4,20})(?:[\s，,、]*\1){2,}", r"\1", text)


class SakuraUnavailable(RuntimeError):
    """Transient failure. Do not cache fallback text as a successful translation."""


_MAC_QUEUE = threading.Lock()


def mac_endpoint(binding: Path, sakura_url: str) -> str:
    # The trusted Worker destination comes only from the administrator's
    # private file, never from the editable API URL or a redirect.
    if not binding.is_file():
        return ""
    try:
        address = binding.read_text().strip().rstrip("/")
        u = urllib.parse.urlsplit(address)
        local = urllib.parse.urlsplit(sakura_url)
        u_port = u.port
        u_host = u.hostname or ""
        ip_obj = ipaddress.IPv4Address(u_host) if u_host else None
    except (OSError, ValueError) as exc:
        raise SakuraUnavailable("Mac 后台绑定无效") from exc
    if (u.scheme != "http" or u_port != 8081 or not ip_obj
            or str(ip_obj) != u_host
            or not ip_obj.is_private
            or address != f"http://{u_host}:8081"):
        raise SakuraUnavailable("Mac 后台绑定无效")
    try:
        local_port = local.port
    except ValueError:
        return ""
    if local.hostname != u_host or local_port != 8080:
        return ""
    return address + "/sakura/translate"


def managed_request(session, endpoint, payload):
    keyfile = Path("/config/embysubrefiner-v2/private/worker.key")
    if not keyfile.is_file():
        raise SakuraUnavailable("缺少 Mac 后台配对信息")
    key = keyfile.read_text().strip()
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise SakuraUnavailable("Mac 后台配对信息无效")
    with _MAC_QUEUE:
        session.trust_env = False
        for delay in (0, 2, 6):
            if delay:
                time.sleep(delay)
            try:
                response = session.post(
                    endpoint, json=payload, timeout=(4, 225), allow_redirects=False,
                    headers={"Authorization": "Bearer " + key},
                )
            except requests.ConnectionError:
                continue
            except requests.RequestException:
                break
            if response.status_code == 200:
                return response
            if response.status_code not in (429, 502, 503, 504):
                break
    raise SakuraUnavailable("Mac 翻译暂不可用，已保留原文件，请稍后重试")


class Translator:
    """Translates titles, plots, and subtitles to Simplified Chinese."""

    def __init__(
        self,
        provider: str = "gemini",
        api_key: str = "",
        model: str = DEFAULT_GEMINI_MODEL,
        base_url: str = "",
        proxy: Optional[str] = None,
        use_mp_proxy: bool = True,
        plot_translate_mode: str = "follow_ai",
        dict_pack: Optional[Any] = None,
        custom_glossary: str = "",
        dict_pack_skip_titles: bool = False,
        ai_override_javdb_title: bool = False,
        worker_binding: Optional[Path] = None,
    ):
        self.provider = (provider or "gemini").lower().strip()
        self.api_key = (api_key or "").strip()
        if self.provider == "gemini":
            self.model = _normalize_gemini_model(model)
        elif self.provider == "sakura":
            self.model = (model or DEFAULT_SAKURA_MODEL).strip()
        else:
            self.model = (model or "deepseek-chat").strip()
        self.base_url = (base_url or "").strip()
        self._mac_binding_error = ""
        try:
            self.mac_url = (
                mac_endpoint(worker_binding, self.base_url)
                if worker_binding and self.provider == "sakura" else ""
            )
        except SakuraUnavailable as exc:
            self.mac_url = ""
            self._mac_binding_error = str(exc)
            self._log_warn(f"[JavOrganizer] {exc}，已禁用 Mac 后台直连")
        self.proxy = self._resolve_proxy(proxy, use_mp_proxy)
        mode = (plot_translate_mode or "follow_ai").lower().strip()
        self.plot_translate_mode = mode if mode in ("follow_ai", "google", "off") else "follow_ai"
        self.dict_pack = dict_pack
        self.dict_pack_skip_titles = bool(dict_pack_skip_titles)
        self.ai_override_javdb_title = bool(ai_override_javdb_title)
        self.custom_glossary_entries = parse_custom_glossary(custom_glossary)
        self._thread = threading.local()
        self._health_lock = threading.Lock()
        self.consecutive_errors = 0
        self.cooldown_until = 0

    @property
    def last_ai_error(self):
        return getattr(self._thread, "error", "")

    @last_ai_error.setter
    def last_ai_error(self, error):
        self._thread.error = error
        with self._health_lock:
            if not error:
                self.consecutive_errors = self.cooldown_until = 0
            elif not error.startswith(("safety_", "blocked:", "missing_")):
                self.consecutive_errors += 1
                if self.consecutive_errors >= 3:
                    self.cooldown_until = int(time.time()) + 300

    def build_sakura_glossary(
        self,
        text: str,
        extra_entries: Optional[List[Tuple[str, str, str]]] = None,
        max_entries: int = 30,
    ) -> str:
        """Select matching glossary terms for the input text with custom entries overriding built-ins."""
        src_text = (text or "").strip()
        if not src_text:
            return ""
        merged: Dict[str, Tuple[str, str, str]] = {}
        for group in (SAKURA_BUILTIN_GLOSSARY, extra_entries or [], self.custom_glossary_entries):
            for s, d, n in group:
                if s and d and s in src_text:
                    merged[s] = (s, d, n)
        if not merged:
            return ""
        ordered = sorted(merged.values(), key=lambda x: len(x[0]), reverse=True)[:max_entries]
        lines = [f"{s}->{d} #{n}" if n else f"{s}->{d}" for s, d, n in ordered]
        return "\n".join(lines)

    def _extract_actress_glossary(
        self,
        actors: Optional[List[Any]],
        source_texts: Optional[List[str]] = None,
    ) -> List[Tuple[str, str, str]]:
        """Lookup Chinese actress names from dict_pack and built-in actress map before metadata actors are rewritten."""
        dp = getattr(self, "dict_pack", None)
        dp_ok = bool(dp and getattr(dp, "enabled", False))
        out: List[Tuple[str, str, str]] = []
        seen: set[str] = set()
        actor_names: List[str] = []
        for raw_name in actors or []:
            orig = str(getattr(raw_name, "name", raw_name) or "").strip()
            if not orig or orig in seen:
                continue
            seen.add(orig)
            actor_names.append(orig)
            zh_name = None
            if dp_ok:
                try:
                    zh_name = dp.lookup_actress(orig)
                except Exception:
                    zh_name = None
            if not zh_name:
                zh_name = BUILTIN_ACTRESS_ZH.get(orig)
            if zh_name:
                zh_simp = to_simplified(zh_name.strip())
                if zh_simp and zh_simp != orig:
                    out.append((orig, zh_simp, "女优名"))
        existing_orig = {x[0] for x in out}
        if source_texts and dp_ok and hasattr(dp, "lookup_actresses_in_text"):
            try:
                recovered = dp.lookup_actresses_in_text(source_texts, known_zh_actors=actor_names)
            except Exception:
                recovered = []
            for item in recovered:
                if item and item[0] and item[1] and item[0] not in existing_orig:
                    existing_orig.add(item[0])
                    out.append(item)
        if source_texts:
            joined_src = "\n".join(str(t or "") for t in source_texts if t)
            if joined_src:
                for s, d, note in SAKURA_BUILTIN_GLOSSARY:
                    if note != "女优名" or not s or not d or s in existing_orig:
                        continue
                    s_simp = to_simplified(s)
                    if s in joined_src or (s_simp and s_simp in joined_src):
                        existing_orig.add(s)
                        out.append((s, to_simplified(d), "女优名"))
        return out

    def apply_builtin_actress_names(self, meta: JavMetadata) -> None:
        """Fallback-translate meta.actors using BUILTIN_ACTRESS_ZH when dict_pack lacks an actress."""
        if not meta or not getattr(meta, "actors", None):
            return
        seen_lower: set[str] = set()
        new_actors = []
        for actor in meta.actors:
            is_str = isinstance(actor, str)
            raw = (actor if is_str else getattr(actor, "name", "") or "").strip()
            if not raw:
                continue
            zh = BUILTIN_ACTRESS_ZH.get(raw)
            final_name = to_simplified(zh.strip()) if zh else raw
            low = final_name.lower()
            if low in seen_lower:
                continue
            seen_lower.add(low)
            if is_str:
                new_actors.append(final_name)
            else:
                actor.name = final_name
                new_actors.append(actor)
        meta.actors = new_actors

    def is_ai_ready(self) -> bool:
        """Return True when the configured AI translation provider has sufficient credentials/endpoint."""
        if self.cooldown_until > time.time():
            return False
        if self.provider == "gemini":
            return bool(self.api_key)
        if self.provider == "openai":
            return bool(self.api_key or (self.base_url and _is_private_or_local_url(self.base_url)))
        if self.provider == "sakura":
            return bool(self.base_url)
        return False

    @staticmethod
    def _resolve_proxy(proxy: Optional[str], use_mp_proxy: bool) -> str:
        p = (proxy or "").strip()
        if not p and use_mp_proxy:
            try:
                from app.core.config import settings  # type: ignore

                mp_proxy = getattr(settings, "PROXY_HOST", None) or getattr(settings, "PROXY", None)
                if isinstance(mp_proxy, dict):
                    p = mp_proxy.get("https") or mp_proxy.get("http") or ""
                elif isinstance(mp_proxy, str):
                    p = mp_proxy.strip()
            except Exception:
                pass
            if not p:
                p = os.environ.get("https_proxy") or os.environ.get("http_proxy") or ""
        if p and not p.startswith("http"):
            p = f"http://{p}"
        return p

    def _translate_google(self, text: str) -> str:
        if not text:
            return ""
        url = (
            "https://translate.googleapis.com/translate_a/single"
            f"?client=gtx&sl=auto&tl=zh-CN&dt=t&q={urllib.parse.quote(text)}"
        )
        proxies = {"http": self.proxy, "https": self.proxy} if self.proxy else None
        try:
            r = requests.get(url, proxies=proxies, timeout=15)
            if r.status_code != 200:
                return ""
            data = r.json()
            if isinstance(data, list) and data and isinstance(data[0], list):
                return "".join(seg[0] for seg in data[0] if isinstance(seg, list) and seg and seg[0]).strip()
        except Exception:
            return ""
        return ""

    @staticmethod
    def _log_warn(msg: str) -> None:
        try:
            from app.log import logger  # type: ignore

            logger.warning(msg)
        except Exception:
            pass

    @staticmethod
    def _build_gemini_config():
        try:
            from google.genai import types  # type: ignore

            off_threshold = getattr(types.HarmBlockThreshold, "OFF", types.HarmBlockThreshold.BLOCK_NONE)
            cats = [
                types.HarmCategory.HARM_CATEGORY_HARASSMENT,
                types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
                types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
                types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
            ]
            return types.GenerateContentConfig(
                safety_settings=[types.SafetySetting(category=c, threshold=off_threshold) for c in cats]
            )
        except Exception:
            return None

    def _translate_gemini(self, prompt: str) -> str:
        if not self.api_key:
            self.last_ai_error = "missing_api_key"
            return ""
        http_client = None
        try:
            import httpx
            from google import genai  # type: ignore

            http_opts: Dict[str, object] = {}
            if self.base_url:
                http_opts["base_url"] = self.base_url
            if self.proxy:
                http_client = httpx.Client(proxy=self.proxy, timeout=30)
                http_opts["httpx_client"] = http_client
            client = genai.Client(api_key=self.api_key, http_options=http_opts or None)
            cfg_obj = self._build_gemini_config()
            kwargs: Dict[str, object] = {"model": self.model, "contents": prompt}
            if cfg_obj is not None:
                kwargs["config"] = cfg_obj
            resp = client.models.generate_content(**kwargs)
            txt = (getattr(resp, "text", None) or "").strip()
            if txt and is_ai_refusal(txt):
                self.last_ai_error = "safety_refusal"
                self._log_warn(f"[JavOrganizer] Gemini 触发安全拒答 ({self.model})，已放弃该结果并自动降级: {txt[:80]}")
                return ""
            if txt:
                self.last_ai_error = ""
                return txt

            pf = getattr(resp, "prompt_feedback", None)
            block_reason = getattr(pf, "block_reason", None) if pf is not None else None
            cands = getattr(resp, "candidates", None) or []
            finish_reason = getattr(cands[0], "finish_reason", None) if cands else None
            if block_reason:
                reason = f"blocked:{block_reason}"
            elif finish_reason:
                reason = f"finish:{finish_reason}"
            else:
                reason = "empty_response"
            self.last_ai_error = reason
            self._log_warn(f"[JavOrganizer] Gemini 未返回译文 ({self.model}): {reason}")
            return ""
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:120]}"
            self.last_ai_error = err
            self._log_warn(f"[JavOrganizer] Gemini 调用异常 ({self.model}): {err}")
            return ""
        finally:
            if http_client is not None:
                try:
                    http_client.close()
                except Exception:
                    pass

    def _translate_openai(self, prompt: str) -> str:
        target_base = self.base_url or "https://api.deepseek.com"
        is_local = _is_private_or_local_url(target_base)
        if not self.api_key and not is_local:
            self.last_ai_error = "missing_api_key"
            return ""
        http_client = None
        try:
            import httpx
            from openai import OpenAI  # type: ignore

            if is_local:
                # Bypass MP proxy and env proxies for LAN/localhost OpenAI-compatible endpoints
                http_client = httpx.Client(trust_env=False, timeout=httpx.Timeout(60.0, connect=3.0))
                api_key = self.api_key or "sk-local"
            else:
                http_client = httpx.Client(proxy=self.proxy, timeout=30) if self.proxy else None
                api_key = self.api_key
            client = OpenAI(
                api_key=api_key,
                base_url=target_base,
                http_client=http_client,
            )
            resp = client.chat.completions.create(
                model=self.model or "deepseek-chat",
                messages=[
                    {"role": "system", "content": "你是一个专业的日本影视元数据与字幕翻译助手，只输出翻译后的简体中文结果，不要添加任何多余解释。"},
                    {"role": "user", "content": prompt},
                ],
                temperature=0.3,
            )
            out_txt = (resp.choices[0].message.content or "").strip()
            if out_txt and is_ai_refusal(out_txt):
                self.last_ai_error = "safety_refusal"
                self._log_warn(f"[JavOrganizer] OpenAI/兼容模型触发安全拒答 ({self.model})，已放弃该结果并自动降级: {out_txt[:80]}")
                return ""
            if out_txt:
                self.last_ai_error = ""
            else:
                self.last_ai_error = "empty_response"
            return out_txt
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:120]}"
            self.last_ai_error = err
            self._log_warn(f"[JavOrganizer] OpenAI/兼容调用异常 ({self.model}): {err}")
            return ""
        finally:
            if http_client is not None:
                try:
                    http_client.close()
                except Exception:
                    pass

    def _clean_sakura_output(
        self,
        raw_text: str,
        extra_glossary: Optional[List[Tuple[str, str, str]]] = None,
    ) -> str:
        if not raw_text:
            return ""
        cleaned = _apply_actress_name_fallback(raw_text, extra_glossary)
        cleaned = _fix_actress_romaji_tail(cleaned, extra_glossary)
        return _clean_sakura_masked_artifacts(cleaned)

    def _call_sakura_once(
        self,
        sess: requests.Session,
        url: str,
        headers: Dict[str, str],
        proxies: Optional[Dict[str, str]],
        req_timeout: Tuple[float, float],
        user_prompt: str,
        src_len: int,
        temperature: float = 0.3,
        frequency_penalty: float = 0.05,
    ) -> str:
        payload = {
            "model": self.model or DEFAULT_SAKURA_MODEL,
            "messages": [
                {"role": "system", "content": SAKURA_V3_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "top_p": 0.8,
            "frequency_penalty": frequency_penalty,
            "max_tokens": min(2048, max(256, src_len * 3)),
        }
        if self.mac_url:
            r = managed_request(sess, self.mac_url, payload)
        else:
            r = sess.post(url, json=payload, headers=headers, proxies=proxies, timeout=req_timeout)
        if r.status_code != 200:
            self.last_ai_error = f"http_{r.status_code}"
            self._log_warn(f"[JavOrganizer] Sakura 接口返回异常状态 {r.status_code} ({self.model}): {r.text[:120]}")
            return ""
        data = r.json() or {}
        choices = data.get("choices") or []
        msg = choices[0].get("message") if choices and isinstance(choices[0], dict) else {}
        out_txt = str((msg or {}).get("content") or "").strip()
        if out_txt and is_ai_refusal(out_txt):
            self.last_ai_error = "safety_refusal"
            self._log_warn(f"[JavOrganizer] Sakura 触发安全拒答 ({self.model})，已放弃: {out_txt[:80]}")
            return ""
        if not out_txt:
            self.last_ai_error = "empty_response"
            return ""
        self.last_ai_error = ""
        return out_txt

    def _translate_sakura(
        self,
        text: str,
        glossary: str = "",
        history: str = "",
        extra_glossary: Optional[List[Tuple[str, str, str]]] = None,
    ) -> str:
        """Translate Japanese text using Sakura-GalTransl v3 prompt template via llama.cpp/OpenAI HTTP API."""
        src = (text or "").strip()
        if not src:
            return ""
        if self.cooldown_until > time.time():
            return ""
        url = _build_sakura_chat_url(self.base_url)
        if not url:
            self.last_ai_error = "missing_base_url"
            return ""

        effective_glossary = glossary.strip() if glossary and glossary.strip() else self.build_sakura_glossary(src, extra_entries=extra_glossary)

        parts: List[str] = []
        if history and history.strip():
            parts.append(f"历史翻译：{history.strip()}\n")
        parts.append("参考以下术语表（可为空，格式为src->dst #备注）：")
        if effective_glossary:
            parts.append(effective_glossary)
        parts.append("根据以上术语表的对应关系和备注，结合历史剧情和上下文，将下面的文本从日文翻译成简体中文：")
        parts.append(src)
        user_prompt = "\n".join(parts)

        is_local = _is_private_or_local_url(url)
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        sess = None
        try:
            sess = requests.Session()
            if is_local:
                sess.trust_env = False
                proxies = None
                req_timeout = (3.0, 90.0)
            else:
                proxies = {"http": self.proxy, "https": self.proxy} if self.proxy else None
                req_timeout = (10.0, 90.0)
            raw_out = self._call_sakura_once(
                sess, url, headers, proxies, req_timeout, user_prompt, len(src),
                temperature=0.3, frequency_penalty=0.05,
            )
            if not raw_out:
                return ""
            out_txt = self._clean_sakura_output(raw_out, extra_glossary)
            if (
                out_txt
                and src.count("\n") < 3
                and (_REPEAT_DEGEN_RE.search(out_txt) or _LINGERING_KANA_RE.search(out_txt))
            ):
                orig_kana = sum(len(m.group(0)) for m in _LINGERING_KANA_RE.finditer(out_txt))
                orig_rep = bool(_REPEAT_DEGEN_RE.search(out_txt))
                # Keep native Sakura-v3 prompt intact on retry; only tune sampling to avoid echoing instructions.
                retry_raw = self._call_sakura_once(
                    sess, url, headers, proxies, req_timeout, user_prompt, len(src),
                    temperature=0.1, frequency_penalty=0.25,
                )
                retry_txt = self._clean_sakura_output(retry_raw, extra_glossary)
                if retry_txt:
                    retry_kana = sum(len(m.group(0)) for m in _LINGERING_KANA_RE.finditer(retry_txt))
                    retry_rep = bool(_REPEAT_DEGEN_RE.search(retry_txt))
                    if (orig_rep and not retry_rep) or (not retry_rep and retry_kana < orig_kana):
                        out_txt = retry_txt
            return _collapse_repeated_phrases(out_txt)
        except SakuraUnavailable:
            self._log_warn("[JavOrganizer] Mac 翻译请求失败，未切换到在线翻译")
            raise
        except Exception as e:
            if self.mac_url:
                raise SakuraUnavailable("Mac 翻译结果无效") from None
            err = f"{type(e).__name__}: {str(e)[:120]}"
            self.last_ai_error = err
            self._log_warn(f"[JavOrganizer] Sakura 调用异常 ({url}): {err}")
            return ""
        finally:
            if sess is not None:
                try:
                    sess.close()
                except Exception:
                    pass

    def _lookup_dict_title(self, text: str) -> str:
        if getattr(self, "dict_pack_skip_titles", False):
            return ""
        dp = getattr(self, "dict_pack", None)
        if dp and getattr(dp, "enabled", False) and text and text.strip():
            try:
                hit = dp.lookup_title(text)
                if hit:
                    return to_simplified(hit)
            except Exception:
                return ""
        return ""

    def _translate_sakura_pair(
        self,
        title: str,
        plot: str,
        extra_glossary: Optional[List[Tuple[str, str, str]]] = None,
    ) -> Tuple[str, str]:
        """Translate title and plot in a single native Sakura-v3 two-line request; returns ('', '') to fall back."""
        t_line = re.sub(r"\s*\r?\n+\s*", " ", (title or "")).strip()
        p_line = re.sub(r"\s*\r?\n+\s*", " ", (plot or "")).strip()
        if not t_line or not p_line:
            return "", ""
        if _is_pure_english_text(t_line) or _is_pure_english_text(p_line):
            return "", ""
        combined = f"{t_line}\n{p_line}"
        raw = self._translate_sakura(combined, extra_glossary=extra_glossary)
        if not raw:
            return "", ""
        out_lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        if len(out_lines) < 2:
            return "", ""
        t_zh = to_simplified(out_lines[0])
        p_zh = to_simplified(" ".join(out_lines[1:]))
        if not t_zh or not p_zh:
            return "", ""
        if _is_pure_english_text(t_zh) or _is_pure_english_text(p_zh):
            return "", ""
        return t_zh, p_zh

    def _translate_sakura_with_en_fallback(
        self,
        text: str,
        history: str = "",
        extra_glossary: Optional[List[Tuple[str, str, str]]] = None,
    ) -> str:
        """Translate via Sakura, falling back to Google Translate when input/output is pure English."""
        src = (text or "").strip()
        if not src:
            return ""
        if not self.mac_url and _is_pure_english_text(src):
            g_out = self._translate_google(src)
            if g_out and _CJK_RE.search(g_out):
                return to_simplified(g_out)
        out = self._translate_sakura(src, history=history, extra_glossary=extra_glossary)
        if not self.mac_url and out and _is_pure_english_text(out):
            g_out = self._translate_google(src)
            if g_out and _CJK_RE.search(g_out):
                return to_simplified(g_out)
        return to_simplified(out) if out else ""

    def translate_text(
        self,
        text: str,
        kind: str = "title",
        extra_glossary: Optional[List[Tuple[str, str, str]]] = None,
    ) -> str:
        if not text or not text.strip():
            return ""
        if kind == "title":
            dict_hit = self._lookup_dict_title(text)
            if dict_hit:
                return dict_hit
        if self.provider == "off":
            return to_simplified(text)

        if self.provider == "sakura" and self.is_ai_ready():
            out = self._translate_sakura_with_en_fallback(text, extra_glossary=extra_glossary)
            if out:
                return out
        elif self.provider in ("gemini", "openai") and self.is_ai_ready():
            if kind == "title":
                prompt = f"将以下日本成人影片标题精准翻译为自然流畅的简体中文，只输出译文：\n{text}"
            else:
                prompt = f"将以下日本成人影片剧情简介精准翻译为自然流畅的简体中文，只输出译文：\n{text}"
            out = self._translate_gemini(prompt) if self.provider == "gemini" else self._translate_openai(prompt)
            if out:
                return to_simplified(out)

        if self.mac_url:
            raise SakuraUnavailable("Mac 未返回可用译文")
        # Fallback: free Google Translate
        g_out = self._translate_google(text)
        return to_simplified(g_out or text)

    def translate_plot(
        self,
        plot: str,
        extra_glossary: Optional[List[Tuple[str, str, str]]] = None,
    ) -> str:
        if not plot or not plot.strip():
            return ""
        if self.plot_translate_mode == "off":
            return ""
        if self.plot_translate_mode == "google":
            return to_simplified(self._translate_google(plot) or plot)
        return self.translate_text(plot, kind="plot", extra_glossary=extra_glossary)

    def translate_metadata(
        self,
        meta: JavMetadata,
        extra_glossary: Optional[List[Tuple[str, str, str]]] = None,
    ) -> JavMetadata:
        src_texts = [meta.original_title or meta.title or "", meta.plot or ""]
        extracted = self._extract_actress_glossary(list(meta.actors or []), source_texts=src_texts) if meta.category != "domestic" else []
        merged_map: Dict[str, Tuple[str, str, str]] = {}
        for item in extracted:
            merged_map[item[0]] = item
        for item in extra_glossary or []:
            if item and item[0] and item[1]:
                merged_map[item[0]] = item
        actress_glossary = list(merged_map.values())
        dp = getattr(self, "dict_pack", None)
        if dp and getattr(dp, "enabled", False) and meta.category != "domestic":
            dp.apply_to_metadata(meta)
        if meta.category != "domestic":
            self.apply_builtin_actress_names(meta)

        has_kana = bool(re.search(r"[\u3040-\u30ff]", meta.title_zh or ""))
        if self.provider == "off":
            if (not meta.title_zh or has_kana) and meta.category != "domestic":
                for cand in (meta.original_title, meta.title, meta.title_zh):
                    hit = self._lookup_dict_title(cand)
                    if hit:
                        meta.title_zh = hit
                        break
            if meta.title_zh:
                meta.title_zh = to_simplified(meta.title_zh)
            if self.plot_translate_mode == "off":
                meta.plot_zh = ""
            elif meta.plot and not meta.plot_zh and self.plot_translate_mode == "google":
                meta.plot_zh = self.translate_plot(meta.plot)
            return meta

        # If JavDB already gave Chinese title without Japanese kana, simplify it (unless ai_override_javdb_title is active)
        override_javdb = bool(
            getattr(self, "ai_override_javdb_title", False)
            and self.is_ai_ready()
            and meta.category != "domestic"
            and not getattr(meta, "title_zh_by_ai", False)
            and (meta.original_title or meta.title)
        )
        if meta.title_zh and not has_kana and not override_javdb:
            meta.title_zh = to_simplified(meta.title_zh)
        elif meta.title or meta.title_zh or meta.original_title:
            dict_hit = ""
            if meta.category != "domestic":
                for cand in (meta.original_title, meta.title, meta.title_zh):
                    dict_hit = self._lookup_dict_title(cand)
                    if dict_hit:
                        break
            if dict_hit:
                meta.title_zh = dict_hit
            else:
                src_for_ai = (
                    (meta.original_title or meta.title or meta.title_zh)
                    if override_javdb
                    else (meta.title_zh or meta.title or meta.original_title)
                )
                paired_done = False
                if (
                    self.provider == "sakura"
                    and self.is_ai_ready()
                    and self.plot_translate_mode == "follow_ai"
                    and meta.plot
                    and not meta.plot_zh
                ):
                    t_pair, p_pair = self._translate_sakura_pair(
                        src_for_ai,
                        meta.plot,
                        extra_glossary=actress_glossary,
                    )
                    if t_pair and p_pair:
                        meta.title_zh = t_pair
                        meta.title_zh_by_ai = True
                        meta.plot_zh = p_pair
                        paired_done = True
                if not paired_done:
                    meta.title_zh = self.translate_text(
                        src_for_ai,
                        kind="title",
                        extra_glossary=actress_glossary,
                    )
                    if self.is_ai_ready() and not self.last_ai_error and meta.title_zh:
                        meta.title_zh_by_ai = True

        if self.plot_translate_mode == "off":
            meta.plot_zh = ""
        elif meta.plot and not meta.plot_zh:
            if self.provider == "sakura" and self.is_ai_ready() and self.plot_translate_mode == "follow_ai":
                p_raw = self._translate_sakura(
                    meta.plot,
                    history=meta.title_zh or "",
                    extra_glossary=actress_glossary,
                )
                if not p_raw and self.mac_url:
                    raise SakuraUnavailable("Mac 未返回可用简介")
                meta.plot_zh = to_simplified(p_raw) if p_raw else to_simplified(self._translate_google(meta.plot) or meta.plot)
            else:
                meta.plot_zh = self.translate_plot(meta.plot, extra_glossary=actress_glossary)

        return meta

    def translate_title_and_plot(
        self,
        title: str,
        plot: str = "",
        fallback_google_on_block: bool = False,
        extra_glossary: Optional[List[Tuple[str, str, str]]] = None,
    ) -> Tuple[str, str, bool]:
        """Translate title and optional plot in one structured AI JSON request. Returns (title_zh, plot_zh, used_ai)."""
        src_title = (title or "").strip()
        src_plot = (plot or "").strip()
        want_plot = bool(src_plot and self.plot_translate_mode == "follow_ai")

        dict_title = self._lookup_dict_title(src_title)
        if dict_title:
            if not want_plot:
                return dict_title, "", True
            out_plot = ""
            used_plot_ai = False
            if self.provider == "sakura" and self.is_ai_ready():
                p_raw = self._translate_sakura(src_plot, history=dict_title, extra_glossary=extra_glossary)
                if p_raw:
                    out_plot = to_simplified(p_raw)
                    used_plot_ai = True
            elif self.provider in ("gemini", "openai") and self.is_ai_ready():
                p_prompt = f"将以下日本成人影片剧情简介精准翻译为自然流畅的简体中文，只输出译文：\n{src_plot}"
                p_raw = self._translate_gemini(p_prompt) if self.provider == "gemini" else self._translate_openai(p_prompt)
                if p_raw:
                    out_plot = to_simplified(p_raw)
                    used_plot_ai = True
            if not out_plot and fallback_google_on_block and not self.mac_url:
                out_plot = to_simplified(self._translate_google(src_plot) or "")
            return dict_title, out_plot, used_plot_ai

        if not self.is_ai_ready() or not src_title:
            if self.mac_url and src_title:
                raise SakuraUnavailable("Mac 翻译暂不可用，已保留原文件，请稍后重试")
            if fallback_google_on_block and src_title:
                t_g = to_simplified(self._translate_google(src_title) or "")
                p_g = to_simplified(self._translate_google(src_plot) or "") if want_plot else ""
                if t_g:
                    return t_g, p_g, False
            return "", "", False

        if self.provider == "sakura":
            # Sakura v3 works best with native plain-text prompt instead of JSON wrapper
            if want_plot:
                t_pair, p_pair = self._translate_sakura_pair(src_title, src_plot, extra_glossary=extra_glossary)
                if t_pair and p_pair:
                    return t_pair, p_pair, True
            out_title = self._translate_sakura_with_en_fallback(src_title, extra_glossary=extra_glossary)
            if not out_title:
                if self.mac_url:
                    raise SakuraUnavailable("Mac 翻译未返回有效标题，已保留原文件，请稍后重试")
                if fallback_google_on_block:
                    t_g = to_simplified(self._translate_google(src_title) or "")
                    p_g = to_simplified(self._translate_google(src_plot) or "") if want_plot else ""
                    if t_g:
                        return t_g, p_g, False
                return "", "", False
            out_plot = ""
            if want_plot:
                out_plot = self._translate_sakura_with_en_fallback(src_plot, history=out_title, extra_glossary=extra_glossary)
                if not out_plot and self.mac_url:
                    raise SakuraUnavailable("Mac 翻译未返回有效简介，已保留原文件，请稍后重试")
                if not out_plot and fallback_google_on_block:
                    out_plot = to_simplified(self._translate_google(src_plot) or "")
            return out_title, out_plot, True

        payload: Dict[str, str] = {"title": src_title}
        if want_plot:
            payload["plot"] = src_plot
        prompt = (
            "你是一个专业的日本影视元数据翻译助手。请将下面 JSON 中的日文/外文字段准确、自然地翻译为流畅的简体中文"
            "（女优姓名请使用中文常见写法如“凉森玲梦”，不要音译为英文拼音），"
            "严格返回相同键名的纯 JSON 对象，不要包含 Markdown 代码块或任何解释：\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        raw = self._translate_gemini(prompt) if self.provider == "gemini" else self._translate_openai(prompt)
        if raw:
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
            try:
                obj = json.loads(cleaned)
                if isinstance(obj, dict) and str(obj.get("title") or "").strip():
                    out_title = to_simplified(str(obj.get("title") or "").strip())
                    out_plot = to_simplified(str(obj.get("plot") or "").strip()) if want_plot else ""
                    if want_plot and not out_plot:
                        p_raw = self._translate_gemini(f"将以下日本成人影片剧情简介精准翻译为自然流畅的简体中文，只输出译文：\n{src_plot}") if self.provider == "gemini" else self._translate_openai(f"将以下日本成人影片剧情简介精准翻译为自然流畅的简体中文，只输出译文：\n{src_plot}")
                        out_plot = to_simplified(p_raw) if p_raw else ""
                        if not out_plot and fallback_google_on_block:
                            out_plot = to_simplified(self._translate_google(src_plot) or "")
                    return out_title, out_plot, True
            except Exception:
                pass

        # Single-request fallback per field (only returns True if AI succeeded, never Google Translate)
        t_prompt = f"将以下日本成人影片标题精准翻译为自然流畅的简体中文（女优名用中文），只输出译文：\n{src_title}"
        t_raw = self._translate_gemini(t_prompt) if self.provider == "gemini" else self._translate_openai(t_prompt)
        if not t_raw:
            if fallback_google_on_block:
                t_g = to_simplified(self._translate_google(src_title) or "")
                p_g = to_simplified(self._translate_google(src_plot) or "") if want_plot else ""
                if t_g:
                    return t_g, p_g, False
            return "", "", False
        out_title = to_simplified(t_raw)
        out_plot = ""
        if want_plot:
            p_prompt = f"将以下日本成人影片剧情简介精准翻译为自然流畅的简体中文，只输出译文：\n{src_plot}"
            p_raw = self._translate_gemini(p_prompt) if self.provider == "gemini" else self._translate_openai(p_prompt)
            out_plot = to_simplified(p_raw) if p_raw else ""
            if not out_plot and fallback_google_on_block:
                out_plot = to_simplified(self._translate_google(src_plot) or "")
        return out_title, out_plot, True

    def translate_srt_blocks(self, srt_text: str, batch_size: int = 25) -> str:
        """Translate SRT subtitle blocks to Simplified Chinese preserving indices & timestamps."""
        blocks = re.split(r"\r?\n\r?\n", srt_text.strip())
        parsed_blocks = []
        for b in blocks:
            lines = [l.rstrip("\r") for l in b.splitlines()]
            if len(lines) >= 3 and "-->" in lines[1]:
                parsed_blocks.append((lines[0], lines[1], "\n".join(lines[2:])))
            elif len(lines) >= 2 and "-->" in lines[0]:
                parsed_blocks.append((str(len(parsed_blocks) + 1), lines[0], "\n".join(lines[1:])))
        if not parsed_blocks:
            return srt_text

        translated_lines: List[str] = []
        if self.provider == "sakura" and self.is_ai_ready():
            sub_batch = max(1, min(batch_size, 8))
            prev_tail = ""
            for i in range(0, len(parsed_blocks), sub_batch):
                chunk = parsed_blocks[i : i + sub_batch]
                flat_inputs = [re.sub(r"\r?\n+", " \\n ", orig_txt.strip()) for _, _, orig_txt in chunk]
                raw = self._translate_sakura("\n".join(flat_inputs), history=prev_tail)
                out_lines = [ln.strip() for ln in raw.splitlines() if ln.strip()] if raw else []
                batch_zh: List[str] = []
                if len(out_lines) == len(chunk):
                    batch_zh = [to_simplified(ln.replace(" \\n ", "\n").replace("\\n", "\n")) for ln in out_lines]
                else:
                    # Fallback to line-by-line Sakura, then Google if unreachable
                    for _, _, orig_txt in chunk:
                        one = self._translate_sakura(orig_txt, history=prev_tail)
                        if one:
                            batch_zh.append(to_simplified(one))
                        elif self.mac_url:
                            raise SakuraUnavailable("Mac 翻译字幕暂不可用，请稍后重试")
                        else:
                            batch_zh.append(to_simplified(self._translate_google(orig_txt) or orig_txt))
                prev_tail = "\n".join(batch_zh[-3:])
                for (seq, ts, _), zh_txt in zip(chunk, batch_zh):
                    translated_lines.append(f"{seq}\n{ts}\n{zh_txt}")
            return "\n\n".join(translated_lines) + "\n"

        for i in range(0, len(parsed_blocks), batch_size):
            chunk = parsed_blocks[i : i + batch_size]
            payload = {str(idx): txt for idx, (_, _, txt) in enumerate(chunk)}
            prompt = (
                "将以下 JSON 字典中每条外语字幕翻译为自然口语化的简体中文，"
                "严格返回相同键名的 JSON 对象，不要包含 Markdown 代码块或任何多余文字：\n"
                + json.dumps(payload, ensure_ascii=False)
            )
            res_map: Optional[Dict[str, str]] = None
            raw = ""
            if self.provider == "gemini" and self.is_ai_ready():
                raw = self._translate_gemini(prompt)
            elif self.provider == "openai" and self.is_ai_ready():
                raw = self._translate_openai(prompt)
            if raw:
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
                try:
                    obj = json.loads(cleaned)
                    if isinstance(obj, dict):
                        res_map = {str(k): str(v) for k, v in obj.items()}
                except Exception:
                    res_map = None

            for idx, (seq, ts, orig_txt) in enumerate(chunk):
                if res_map and str(idx) in res_map:
                    zh_txt = to_simplified(res_map[str(idx)])
                else:
                    zh_txt = self._translate_google(orig_txt) or orig_txt
                    zh_txt = to_simplified(zh_txt)
                translated_lines.append(f"{seq}\n{ts}\n{zh_txt}")

        return "\n\n".join(translated_lines) + "\n"
