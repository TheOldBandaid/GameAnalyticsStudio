SELECT r.id AS report, m.code, v.period_start, v.period_end, v.value, v.state
FROM report r
JOIN report_result rr ON rr.report_id = r.id
JOIN result v ON v.id = rr.result_id
JOIN metric m ON m.id = v.metric_id
ORDER BY r.id, rr.display_order;

WITH selected AS (
    SELECT a.period_start, a.period_end, ad.dataset_id
    FROM analysis a JOIN analysis_dataset ad ON ad.analysis_id = a.id
    WHERE a.id = 'product-demo'
), daily AS (
    SELECT pd.* FROM player_day pd JOIN selected s ON s.dataset_id = pd.dataset_id
    WHERE pd.day BETWEEN s.period_start AND s.period_end
)
SELECT count(DISTINCT player_id) AS active,
       count(DISTINCT player_id) FILTER (WHERE revenue > 0) AS paying,
       sum(revenue) AS revenue,
       sum(revenue) / nullif(count(DISTINCT player_id), 0) AS arpu
FROM daily;

WITH selected AS (
    SELECT a.period_start, a.period_end, ad.dataset_id
    FROM analysis a JOIN analysis_dataset ad ON ad.analysis_id = a.id
    WHERE a.id = 'product-demo'
), cohorts AS (
    SELECT pd.*, s.period_end FROM player_dataset pd JOIN selected s ON s.dataset_id = pd.dataset_id
    WHERE pd.registered_on BETWEEN s.period_start AND s.period_end
)
SELECT k.days,
       count(*) FILTER (WHERE c.registered_on + k.days <= c.period_end) AS eligible,
       count(d.player_id) AS returned,
       100.0 * count(d.player_id) /
           nullif(count(*) FILTER (WHERE c.registered_on + k.days <= c.period_end), 0) AS retention
FROM cohorts c CROSS JOIN (VALUES (1), (7)) AS k(days)
LEFT JOIN player_day d ON d.dataset_id = c.dataset_id AND d.player_id = c.player_id
    AND d.day = c.registered_on + k.days AND d.day <= c.period_end
GROUP BY k.days ORDER BY k.days;
