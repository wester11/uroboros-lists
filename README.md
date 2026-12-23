# uroboros-lists

[Русский](#по-русски) · [English](#in-english)

## По-русски

Здесь лежат списки сервисов для роутеров UROBOROS: какие имена сайтов и какие сети принадлежат Telegram, Discord, YouTube, ChatGPT и другим.
По ним роутер понимает, что открывать через VPN. Всего 67 списков. Они собираются сами каждые 6 часов, роутер скачивает их тоже сам.

Игр здесь нет: игровые списки лежат в пакете UROBOROS и обновляются вместе с ним.

### Как это работает

1. Каждые 6 часов сборка на GitHub спрашивает открытые источники (их восемь, они перечислены в [SOURCES.md](SOURCES.md)).
2. Каждое имя проходит проверку. Не пройдёт целая зона (`com.ru`), общая сеть, где живёт пол-интернета (`cloudfront.net`), корень огромной
   компании (`google.com`), российский банк, магазин или госуслуги. Имя одного сервиса не попадает в список другого. Правила лежат в `data/guards.json`.
3. Если списки изменились, сборка подписывает их и выкладывает.
4. Роутер скачивает перечень `lists/manifest.json`, проверяет подпись и берёт только те файлы, которые изменились.

Роутер пробует три адреса по очереди: `raw.githubusercontent.com`, `cdn.jsdelivr.net` и выпуск (Releases) этого репозитория. Везде лежат одни и те
же подписанные файлы. Если ничего не скачалось или не сошлась сумма, на роутере остаются прежние списки.

### Если источник сломался

- Сайт источника не отвечает, вместо списка пришла страница, список вдруг стал вдвое короче или в разы длиннее: берётся последняя хорошая
  копия этого источника (папка `status/sources`). Остальные источники того же списка остаются свежими. Роутеры ничего не теряют.
- Сменилась лицензия источника: он останавливается, пока её не прочитает человек.
- Сломано больше двух дней: в репозитории сама открывается одна задача (Issues) и сама закрывается, когда всё заработало.
- Один из трёх адресов для роутеров перестал обновляться (больше 30 часов отдаёт старую сборку): это тоже поломка, задача откроется так же.
- У сервиса стало больше 64 имён (больше роутер не проверяет): прежние имена остаются, лишние новые ждут снаружи, пока человек не уберёт ненужные.
- Источник действительно изменился: Actions → `build-lists` → Run workflow, в поле `accept` вписать его имя из `data/sources.json`.

### Работает ли сборка

Файл [`status/last_check.json`](status/last_check.json): `checked_at` это время последней удачной проверки (обновляется раз в день, даже если списки
те же), `problems` это то, что сейчас не работает и с какого времени. Роутеры этот файл не читают: из-за него они ничего не скачивают заново.
Время в `lists/manifest.json` другое: это время последнего **изменения** списков.

### Подпись

Перечень подписан программой `usign` из OpenWrt. Открытый ключ лежит в `keys/lists.pub` и в пакете UROBOROS на роутере, закрытый только в секрете
репозитория `LISTS_SIGNING_KEY`. Его видит один шаг сборки, который не запускает ничего из этого репозитория. Запросы на слияние от
посторонних сборку не запускают, до ключа им не добраться. Сменить ключ можно только вместе с новой версией пакета UROBOROS.

### Что где лежит

| Путь | Что это |
|---|---|
| `lists/` | готовые списки, их перечень `manifest.json` и подпись. Руками не править: их пишет сборка |
| `status/` | последние хорошие копии источников и время последней проверки. Тоже пишет сборка |
| `data/sources.json` | откуда скачиваем: адрес, лицензия, как часто |
| `data/lists.json` | из чего собран каждый список и что в нём лишнее (`skip`) |
| `data/guards.json` | чего в списках не бывает никогда |
| `data/additions.tsv` | наши собственные строки, у каждой записано, откуда она |
| `generator/` | программы сборки (Python 3 без дополнительных библиотек) |
| `tests/` | проверки программ, сети им не нужно |
| `licenses/` | тексты лицензий источников |

### Собрать у себя

```
python3 -m unittest discover -s tests                     проверить программы
python3 generator/build_lists.py --out ПАПКА --status -   собрать списки рядом, ничего здесь не меняя
python3 generator/build_lists.py --probe-sources          только спросить источники
python3 generator/scan_publish.py                         нет ли в файлах секретов
```

Ключей, подписок, паролей, адресов серверов и данных людей здесь нет и не будет: перед каждой выкладкой это проверяет `scan_publish.py`.

## In English

Lists of services for UROBOROS routers: which site names and networks belong to Telegram, Discord, YouTube, ChatGPT and others, so that a router
knows what to open through the VPN. There are 67 lists. They are built automatically every 6 hours, and the routers download them by themselves.

**How they are built.** A GitHub Actions workflow asks eight public sources ([SOURCES.md](SOURCES.md)). Every name passes the rules of
`data/guards.json`: no whole zones, no shared delivery networks or clouds, no roots of giant companies, no Russian banks, shops and state services,
and no name that belongs to another service. When a list has changed, the manifest is signed (`usign`, the open key is `keys/lists.pub`) and
published. The same signed files are at three addresses: raw.githubusercontent.com, jsDelivr and the one release of this repository. A router takes
nothing without a right signature and downloads only the files that have changed.

**When a source breaks.** A source that is down, sends something else, or is suddenly half as long or many times longer is replaced by its last good
copy (`status/sources`); the other sources stay fresh and the routers lose nothing. After two days one issue is opened, and it is closed when the source
is back. The same happens when one of the three addresses keeps an old build for more than 30 hours. A router checks at most 64 names of one service:
the names it has stay, the surplus new ones wait until a person has looked. If the change is real, run the workflow by hand with the id of the source in `accept`.

**Is it alive?** See `checked_at` in [`status/last_check.json`](status/last_check.json): the last successful check, written once a day even when the lists are
the same. The time in `lists/manifest.json` is the last change of the lists.

**Build it yourself.** `python3 generator/build_lists.py --out FOLDER --status -` needs Python 3 and nothing else.

## Лицензии и спасибо / Licences and thanks

Списки собраны из чужого труда. Спасибо / The lists stand on the work of others. Thank you:

- [v2fly/domain-list-community](https://github.com/v2fly/domain-list-community): MIT, © 2018-2019 V2Ray ([text](licenses/v2fly-domain-list-community.txt))
- [1andrevich/Re-filter-lists](https://github.com/1andrevich/Re-filter-lists): MIT, © 2024 Andrevich ([text](licenses/re-filter-lists.txt))
- [ipverse/as-ip-blocks](https://github.com/ipverse/as-ip-blocks): CC0 1.0
- [itdoginfo/allow-domains](https://github.com/itdoginfo/allow-domains): лицензии в репозитории нет, берём с указанием источника / no licence file, used with attribution
- Telegram, Cloudflare, Amazon, DigitalOcean: свои адреса они публикуют сами / their own published address lists

Общей лицензии у этого репозитория нет: у каждого источника свои условия, они в [SOURCES.md](SOURCES.md).
There is no single licence for this repository: every source has its own terms, see [SOURCES.md](SOURCES.md).
