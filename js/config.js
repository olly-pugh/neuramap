/* NeuraMap workbench configuration — the one place deployment settings live.
   NEURA_GRIDQ_URL: base URL of a hosted GridQ (battery sizing) app, e.g. 'https://gridq.example'.
   Leave it empty while GridQ is not hosted: the workbench then says so and offers the local
   command, and each person can point their own browser at a local GridQ (stored in localStorage
   under 'neura_gridq_url', which takes precedence over this value for that browser only). */
window.NEURA_GRIDQ_URL = window.NEURA_GRIDQ_URL || '';
