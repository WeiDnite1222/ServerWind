# ServerWind

Server utility that connects helper and discord bot.


## Installation
Install Git and [uv](https://docs.astral.sh/uv/). ServerWind supports Python 3.12 or newer.

### Clone repository
```
# Main repo
git clone https://repo.weispace.net/wei/ServerWind.git

# Mirror repo
git clone https://github.com/WeiDnite1222/ServerWind.git
```

### Configure a virtual environment and install dependencies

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

From the repository root, run the following command or use `./start.sh` on Linux or macOS.

```sh
uv run --locked python main.py
```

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

### Make your own helper

This tool supports **Wheel API**, a simple plugin system that implemented from [TapLauncher](https://repo.weispace.net/Launcher).
You can create your own helper by creating a plugin. Such as the below example:

#### `myhelper/plugin.toml`

```toml
group = "me"
id = "myhelper"
name = "My First Helper"
version = "1.0.0"
api_version = ">=0.0.4,<0.1"
entrypoint = "__init__.py:entry"
description = "My first plugin to add a helper."
```

#### `myhelper/__init__.py:entry`

```python
import discord 
"""
^^^ Import the package you want
Duo to the limitation of the Plugin System. You can only import modules from the standard library or is used in this plugin.
Other packages may need to be embedded in the plugin directory and import manually. (Binaries are not supported.)
"""

def entry(ctx):
    bot = ctx.get_api("discord.get_bot")() # get the bot instance
    
    # Register a command
    @bot.tree.command(name="ping", description="Cool command")
    async def ping(interaction: discord.Interaction):
        await interaction.response.send_message(
            "Pong!"
        )

    def cleanup():
        # Unregister the command
        if bot.tree.get_command(ping.name) is ping:
            bot.tree.remove_command(ping.name)

    ctx.on_cleanup(cleanup) # bind cleanup event
```

#### Put your plugin into the plugin directory of the working directory. Should be like below:

```text
Working Directory
    plugins/
        myhelper/
            config.toml
            __init__.py
```

#### Enable your plugin with command `/plugin`

On the discord channel that contains your bot, type this command:

```text
/plugin plugin:$GROUP:$NAME enabled:True
```

The variable `$GROUP` is the group name of your plugin, and `$NAME` is the name of your plugin.
For example, the above plugin config example will be like "me:myhelper".

So the command is:

```text
/plugin me:myhelper enabled:True
```

![Command Screenshot](./images/001.png)
![Plugin Enabled](./images/002.png)


And finally tes your helper command:

![Test command](./images/003.png)

![Result](./images/004.png)

### Other commands

Type `/` in Discord to browse all existing commands. (`/help` for legacy stub)

#### General commands

| Command | What it does |
| --- | --- |
| `/help` | List registered commands and their descriptions. (stub) |
| `/hello` | Get a private greeting from the bot. |
| `/echo msg:<message>` | Have the bot repeat your message privately. |
| `/where` | Show the current server and channel in a public reply. |
| `/list_helper` | List registered helpers and their current status. |

#### Bot owner commands

Use `/list_helper` to find a helper name such as `cloudflare-helper`. For plugins, select an autocomplete suggestion or enter the `group:id` from `plugin.toml`.

| Command | What it does |
| --- | --- |
| `/start helper:<name>` | Start a registered helper. |
| `/stop_helper helper:<name>` | Stop a running helper. Currently fails because the command handler omits the helper name. |
| `/restart helper:<name>` | Restart a helper and reload its configuration. |
| `/plugin plugin:<group:id> enabled:<True or False>` | Enable or disable a plugin and save the choice across restarts. |
| `/plugin_state` | Show the ServerWind and plugin API versions, enabled plugin count, and helper count. Requires the built-in `serverwind:test` plugin. |

#### CloudflareHelper commands

Below commands require the `cloudflare-helper` helper to be running.

| Command | What it does | Additional requirements |
| --- | --- | --- |
| `/cf action:help` | List Cloudflare actions. | None |
| `/cf action:update_ddns` | Trigger a DDNS update. | The server must be on the broadcast allowlist. |
| `/cf action:add_channel secret_code:<code>` | Enable DDNS broadcasts in the current channel. | **Manage Server** permission and the `ddnsBroadcastCode` from `config/cf.yaml`. |
| `/cf action:reload` | Reload `config/cf.yaml` without restarting the helper. | None |
