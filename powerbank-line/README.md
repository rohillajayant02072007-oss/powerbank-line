# Power Bank Production Line (Advanced Programming Project)

Simulated 4-station assembly line: Casing -> Battery cell -> Charging PCB -> USB port/end cap.
Python backend (state machine + quality checks), Flask HMI, InfluxDB 2, Grafana, Docker Compose.

## Run

&#x20;   docker compose up --build


* HMI:      http://localhost:5000  (Start / Stop / Reset)
* Grafana:  http://localhost:3000  (login admin / admin, dashboard "Power Bank Production Line")
* InfluxDB: http://localhost:8086  (admin / adminpassword123)

## Defect rules

|Station|Check|Reject reason|
|-|-|-|
|1 Casing|length 100.0 ± 0.4 mm|moulding error|
|2 Battery cell|capacity >= 9500 mAh|cell capacity too low|
|3 Charging PCB|output 5.0 ± 0.25 V|faulty regulator|
|4 USB port/end cap|pull-out force >= 15 N|port loosely mounted|

Machine faults: overtemperature (> 75 °C), random mechanical jam (0.3 % per part). Press RESET to clear.

## AI usage

Code generated with Claude; see report appendix.

Course: Advanced Programming, SRH Fernhochschuless

