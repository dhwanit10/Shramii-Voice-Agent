-- Tomorrow's schedule by technician. "Tomorrow" means tomorrow in India.
SELECT
    t.technician_id,
    t.full_name AS technician,
    s.slot,
    s.service_date,
    v.visit_id,
    c.customer_id,
    c.full_name AS customer,
    v.appliance,
    v.problem,
    v.landmark,
    v.status,
    v.needs_human
FROM shramii.technician_schedule AS s
JOIN shramii.technicians AS t ON t.technician_id = s.technician_id
JOIN shramii.visits AS v ON v.visit_id = s.visit_id
JOIN shramii.customers AS c ON c.customer_id = v.customer_id
WHERE s.status = 'active'
  AND s.service_date = (now() AT TIME ZONE 'Asia/Kolkata')::date + 1
ORDER BY t.technician_id, s.slot;
