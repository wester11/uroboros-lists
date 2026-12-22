# Источники списков

Список собирается из скачиваемых источников (раздел 1) и наших собственных строк (раздел 2). Лицензии записаны так, как мы их прочитали сами.
Where the lists come from: the sources that are downloaded (1), our own rows (2), what is not taken and why (3).

## 1. Скачиваемые источники (`data/sources.json`)

Все опрашиваются каждые 6 часов. Новое берётся сразу; где написано «раз в неделю», оно копится до недели, чтобы роутеры не скачивали список каждый день.

| Источник | Лицензия | Что берём | Как часто меняется |
|---|---|---|---|
| [itdoginfo/allow-domains](https://github.com/itdoginfo/allow-domains) | Файла LICENSE нет, условий в README нет (проверено 14.09.2026, коммит 24c3137e). Используем как список общедоступных имён с указанием источника: решение владельца проекта от 01.12.2026 | Имена сервисов и общие списки (`Services`, `Categories`, `Russia`, `Ukraine`), сети (`Subnets`) | примерно раз в неделю |
| [v2fly/domain-list-community](https://github.com/v2fly/domain-list-community) | MIT, © 2018-2019 V2Ray ([текст](licenses/v2fly-domain-list-community.txt)) | Имена для 53 наших списков; список российских сайтов для защиты | почти каждый день |
| [1andrevich/Re-filter-lists](https://github.com/1andrevich/Re-filter-lists) | MIT, © 2024 Andrevich ([текст](licenses/re-filter-lists.txt)) | `community.lst`: сайты, которые сами не пускают посетителей из России. Берём только то, чего нет в других наших списках | несколько раз в месяц |
| [ipverse/as-ip-blocks](https://github.com/ipverse/as-ip-blocks) | CC0 1.0 (общественное достояние) | Сети Meta (AS32934), X (AS13414, AS35995), Hetzner (AS24940), OVH (AS16276) | каждый день; берём раз в неделю |
| [Telegram](https://core.telegram.org/resources/cidr.txt) | Официальная страница; диапазоны адресов это факт, условий на странице нет | Сети Telegram | когда их меняет Telegram |
| [Cloudflare](https://www.cloudflare.com/ips/) | Официальная страница; опубликовано для настройки сетей | Сети Cloudflare | когда их меняет Cloudflare |
| [Amazon](https://docs.aws.amazon.com/vpc/latest/userguide/aws-ip-ranges.html) | Официальный файл; опубликован для настройки сетей | Сети CloudFront | когда их меняет Amazon |
| [DigitalOcean](https://www.digitalocean.com/geo/google.csv) | Официальный файл; опубликован для геобаз | Сети DigitalOcean | берём раз в неделю |

Текст лицензии MIT и CC0 сверяется при каждой сборке: сменится хоть слово, источник останавливается, пока её не прочитает человек.

Что из этих источников мы не взяли, записано рядом: `skip` в `data/lists.json` (посмотрели и убрали руками), `data/guards.json` (не берём никогда).
Шаблоны v2fly (`keyword:`, `regexp:`), рекламные имена (`@ads`) и китайские ветки (`@cn`) тоже не берутся.

## 2. Наши строки (`data/additions.tsv`)

Строка: `список ⇥ вид ⇥ значение ⇥ источник`. Вид: `domain`, `subnet4`, `subnet6` или `carve4` (диапазон, вырезанный из сетей списка).

| Источник строк | Что это | Сколько |
|---|---|---|
| `own-known-name` | общеизвестное имя сайта сервиса, добавлено нами 01.12.2026; адрес не измерялся | 93 имени в 38 списках |
| `own-discord-voice` | серверы голоса Discord: имя `discord.media`, диапазон Cloudflare по замеру на тестовом роутере проекта 06.12.2026 и две подсети самого Discord. Из списка `discord` диапазон Cloudflare вырезан, чтобы голос шёл мимо обхода | 6 строк: `discord`, `discord_voice` |
| `own-telegram-dc` | диапазон дата-центров Telegram DC2 и DC4 (таблица Telegram Desktop, `mtproto_dc_options.cpp`) | 1 строка: `telegram` |
| `own-steam-report-20260920` | сети Denuvo по сообщению в Steam об ошибке ARC Raiders от 20.09.2026; не подтверждено | 4 строки: `denuvo` |

## 3. Чего мы не берём

- **Игры.** Их списки лежат в пакете UROBOROS и обновляются вместе с ним: это снимок чужих списков без лицензии, сюда он не попадает.
- **Источники под GPL и без лицензии**: blackmatrix7, runetfreedom, выгрузка реестра zapret-info. И **RIPEstat**: его условия запрещают раздавать данные.
- **Код** Podkop, Forkop, TACHYON и других проектов.
- **Ключи, подписки, адреса серверов, данные людей.** Перед каждой выкладкой `generator/scan_publish.py` ищет их шаблоны.
