# Аналитика игровой студии

Две консольные реализации: анализ конкурентов и расчёт показателей собственной игры. Python — процедурная, Java — объектно-ориентированная. Внешние библиотеки не нужны.

Требуются Python 3.8+ или JDK 11+. Команды выполняются из этой папки.

```powershell
python Python/analytics.py market examples/market.json python-market-result.json
python Python/analytics.py product examples/product.json python-product-result.json
```

```powershell
javac --release 11 -encoding UTF-8 Java/Analytics.java
java -cp Java Analytics market examples/market.json java-market-result.json
java -cp Java Analytics product examples/product.json java-product-result.json
```

Примеры содержат учебные данные. Результат сохраняется в JSON как черновик отчёта. Для повторного запуска укажите новое имя выходного файла.

## PostgreSQL и DBeaver

Для БД требуется PostgreSQL 15+; проект проверен на PostgreSQL 18. Создайте пустую базу `game_analytics` в DBeaver. Выполните в ней `Database/schema.sql` либо команду `init` ниже. Повторно создавать таблицы в заполненной базе не нужно.

```powershell
python -m venv .venv
.venv/Scripts/python -m pip install -r Database/requirements.txt
$env:DATABASE_URL='postgresql://USER:PASSWORD@127.0.0.1:5432/game_analytics?connect_timeout=3'
.venv/Scripts/python Database/storage.py init
.venv/Scripts/python Database/storage.py load product examples/product.json
.venv/Scripts/python Database/storage.py load market examples/market.json
javac --release 11 -encoding UTF-8 Java/Analytics.java
.venv/Scripts/python Database/storage.py run product-demo python
.venv/Scripts/python Database/storage.py run product-demo java
.venv/Scripts/python Database/storage.py run market-demo python
.venv/Scripts/python Database/storage.py run market-demo java
```

В строке подключения замените пользователя, пароль и порт на свои. Загрузчик сохраняет данные в 21 таблицу. Общий модуль читает из них входной пакет, запускает выбранную программу и записывает результаты и версию отчёта. JSON-файлы запусков сохраняются в `output/`. SQL для просмотра и ручной сверки показателей находится в `Database/queries.sql`.

Повторная загрузка того же пакета не добавляет строки. Изменённый пакет с прежним ID отклоняется; для новой версии нужны новые ID анализа и изменённых снимков. Сохранённые снимки и результаты не редактируются.

## Тесты

```powershell
.venv/Scripts/python -m unittest discover -s tests -v
```

Требуются подключение `DATABASE_URL`, Python 3.10+ и JDK 11+. Восемь тестов проверяют изоляцию данных игр, зрелость когорт, точность денег, временные снимки, исторический отбор, повторный импорт, целостность связей и откат записи отчёта. Расчётные сценарии выполняются на обеих реализациях. Тесты создают отдельную схему `test_analytics_*` и удаляют её после завершения; таблицы основной схемы не меняются.

В Git включаются Python, Java, Database, tests, examples, README и requirements. Каталог сервера PostgreSQL, пароли, `.venv`, скомпилированные классы и выходные файлы в репозиторий не добавляются.
