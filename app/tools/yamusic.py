"""Яндекс Музыка в браузере: «Моя волна» и «Мне нравится» голосом.
Открываем music.yandex.ru и нажимаем нужную кнопку через UI Automation (так же, как программа чтения с экрана): прямых ссылок на запуск
волны у сайта нет. Если кнопку найти не удалось, Джей честно говорит об этом (медиаклавишу «плей» не жмёт: она переключает и могла бы поставить на паузу уже играющее)."""
import logging
import time

from .tabs import BROWSERS, HEAD, _quote

log = logging.getLogger("yamusic")

HOME = "https://music.yandex.ru/"
WAVE_RE = r"(?i)мо(я|ю|ей) волн"
LIKED_RE = r"(?i)мне нравится|понравивш"
PLAY_RE = r"(?i)^(слушать|воспроизвести|играть|включить|play)$"
LIKED_NAMES = ("мне нравится", "понравившееся", "понравившиеся", "любимое", "моя музыка", "лайкнутое")

CLICK = HEAD + r"""
$deadline=(Get-Date).AddSeconds(%d); $re='%s'
$bc=New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty,[System.Windows.Automation.ControlType]::Button)
$lc=New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty,[System.Windows.Automation.ControlType]::Hyperlink)
$any=New-Object System.Windows.Automation.OrCondition($bc,$lc)
$wc=New-Object System.Windows.Automation.PropertyCondition($A::ControlTypeProperty,[System.Windows.Automation.ControlType]::Window)
while((Get-Date) -lt $deadline){
  foreach($w in $root.FindAll($T::Children,$wc)){
    if($w.Current.Name -notmatch 'Музык|Yandex Music'){continue}
    if($names -notcontains (Proc-Of $w)){continue}
    foreach($e in $w.FindAll($T::Descendants,$any)){
      if($e.Current.Name -match $re){
        try{ $e.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke(); 'ok:'+$e.Current.Name; exit }catch{}
      } } }
  Start-Sleep -Milliseconds 800
}
'none'
"""


class YandexMusic:
    def __init__(self, open_url, ps, media_play, saved_url=lambda: "", sleep=time.sleep):
        self.open_url, self.ps, self.media_play, self.saved_url, self.sleep = open_url, ps, media_play, saved_url, sleep

    def _click(self, pattern, seconds):
        script = CLICK % (_quote(list(BROWSERS)), int(seconds), pattern)
        code, out = self.ps(script, int(seconds) + 25)
        return code == 0 and "ok:" in (out or "")

    def wave(self):
        self.open_url(HOME)
        self.sleep(2)
        if self._click(WAVE_RE, 25):
            return "Включил «Мою волну» в Яндекс Музыке."
        return ("Открыл Яндекс Музыку, но кнопку «Моя волна» не нашёл: страница ещё грузится или вы не вошли в аккаунт. "
                "Нажмите «Моя волна» сами.")

    def liked(self):
        url = self.saved_url()
        if url:
            self.open_url(url)
            self.sleep(2)
            if self._click(PLAY_RE, 25):
                return "Включил «Мне нравится» в Яндекс Музыке."
            return "Открыл твой плейлист «Мне нравится», но кнопку воспроизведения не нашёл. Нажми «Слушать» сам."
        self.open_url(HOME)
        self.sleep(2)
        if self._click(LIKED_RE, 15):
            self.sleep(2)
            if self._click(PLAY_RE, 20):
                return "Включил «Мне нравится» в Яндекс Музыке."
            return "Открыл «Мне нравится», но кнопку воспроизведения не нашёл. Нажми «Слушать» сам."
        return ("Не нашёл на сайте «Мне нравится» и не знаю адрес твоего плейлиста. Открой его один раз и скажи: "
                "«запомни эту страницу как мне нравится». Дальше буду включать его сам.")

    def run(self, what="wave"):
        what = str(what or "wave").lower()
        if what in ("wave", "волна"):
            return self.wave()
        if what in ("liked", "favorite", "понравившееся"):
            return self.liked()
        if what == "open":
            self.open_url(HOME)
            return "Открыл Яндекс Музыку."
        return "Ошибка: what = wave, liked или open."
