# ServerWind


## Installation
Install Git and [uv](https://docs.astral.sh/uv/). ServerWind supports Python 3.12 or newer.
For local development, uv uses Python 3.14.1 from `.python-version` and downloads it if needed.

### Clone repository
```
# Main repo
git clone https://repo.weispace.net/wei/ServerWind.git

# Mirror repo
git clone https://github.com/WeiDnite1222/ServerWind.git
```

### Configure virtual environment and install dependencies

```
cd ServerWind
uv sync --locked
```

## Usage

### Create `.env` file

```
DISCORD_TOKEN="YOUR-TOKEN-HERE"
```
Replace `YOUR-TOKEN-HERE` to your Discord bot token.

### Start the tool

From the repository root, run the following command or use `./start.sh` on Unix.

```sh
uv run --locked python main.py
```

Use `uv add` and `uv remove` to manage dependencies. Commit both `pyproject.toml` and `uv.lock` when dependencies change.

### Use CF DDNSUpdater

#### Go to Cloudflare Dashboard > Click profile icon > Profile > Create Token > Edit zone token to generate token

Open 'config/cf.yaml' and replace some values.

```
allowedBroadcastServer: []
cfSecret: YOUR-CF-SECRET-KEY # Replace to your cf secret token
doIPCheckInterval: 600 # Next IP check interval (sec)
timeout: 10 # Positive timeout in seconds for each HTTP connection and read
refreshDDNSWhenStartup: true # Refresh once on startup, independently of doUpdate
doUpdate: true # Update on IP changes and retry failed updates at the next IP check
domains: [] # subdomains that you want auto-update (Example: { "name": "www.example.com", "proxied": true })
zone: null # zone of your domain name (such as example.com)
ddnsBroadcastCode: code-here # IMPORTANT: Replace it that only you know
maintenancePageDNS: "" # Maintenance page DNS name, such as maintenance.example.com
maintenancePageURL: "" # Deprecated fallback. Use maintenancePageDNS instead.
```

For dns item, use this template:

```
{
  "name": "www.example.com", # DNS name
  "proxied": false, # Enable proxy (Enable this if you want to hide your server's real IP)
  "type": "A", # or "CNAME", "AAA", "TEXT", "MX"
  "allowMaintenance": true # Redirect to maintenancePageDNS if maintenance mode is enabled.
}
```

Remember to restart the tool after you save the config file.
