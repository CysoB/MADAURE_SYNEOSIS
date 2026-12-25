"""New languages: detection, countries named in each script, words that are not countries."""

from __future__ import annotations

import pytest

from synoesis.core.geo import detect_countries
from synoesis.core.seas import sea_at
from synoesis.processing.language import detect_language


@pytest.mark.parametrize(
    ("text", "language"),
    [
        ("布達佩斯區政府禁公部門用AI製圖", "zh-hant"),
        ("多家银行系统遭入侵 柬埔寨国家银行实施临时转账限额", "zh"),
        ("内年度の予算案を閣議決定した", "ja"),
        ("내년부터 군부대 경비에 민간 투입", "ko"),
        ("Генсек НАТО відреагував на збиття російської ракети у Фінляндії", "uk"),
        ("Путин обсудил с членами Совбеза совершенствование подготовки", "ru"),
        ("Rosja zwiększa pobór do armii. Putin podpisał dekret o mobilizacji", "pl"),
        ("Libya mở cửa trở lại sân bay Tripoli sau 12 năm ngừng hoạt động", "vi"),
        ("السلطات الجزائرية تعلن عن إجراءات جديدة لحماية الحدود", "ar"),
    ],
)
def test_language(text: str, language: str) -> None:
    assert detect_language(text, None) == language


@pytest.mark.parametrize(
    ("text", "countries"),
    [
        ("Mỹ và Trung Quốc đàm phán tại Bắc Kinh", {"US", "CN"}),
        ("Ca sĩ Mỹ Linh biểu diễn", set()),
        ("Кроме того, Россия и Китай договорились", {"RU", "CN"}),
        ("Генсек НАТО відреагував на збиття російської ракети у Фінляндії", {"RU", "FI"}),
        ("Polska i Niemcy krytykują Rosję", {"PL", "DE", "RU"}),
        ("印度洋海啸预警", set()),
        ("马里军队在加奥遇袭", {"ML"}),
        ("수단과 방법을 가리지 않는다", set()),
        ("북한이 미사일을 발사했다", {"KP"}),
        ("Le Mali et le Niger", {"ML", "NE"}),
    ],
)
def test_countries_in_each_script(text: str, countries: set[str]) -> None:
    assert set(detect_countries(text)) == countries


def test_a_point_at_sea_has_a_sea_and_no_country() -> None:
    assert sea_at(12.6, 43.3) == "mer Rouge"
    assert sea_at(48.8, 2.3) is None
