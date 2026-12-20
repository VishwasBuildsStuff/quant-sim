# HFT ML Market Connection Experiments

This guide relates to prototype market-data connectors in hft-ml. The presence of connection code does not establish that a provider is reachable, that data is real time, or that values are suitable for trading.

Check each connector's endpoint, credentials, delay, throttling, error handling, and data normalization. Do not commit API keys. The primary EXCHEQUER workflow does not depend on these connectors and does not route broker orders.
