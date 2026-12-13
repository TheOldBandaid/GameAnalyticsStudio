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
