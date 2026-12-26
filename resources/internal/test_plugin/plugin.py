import discord


def start(ctx):
    bot = ctx.get_api("discord.get_bot")()
    version = ctx.get_api("app.version")
    helpers = ctx.get_api("helpers.statuses")
    plugins = ctx.get_api("plugins.statuses")

    @bot.tree.command(name="plugin_state", description="Check ServerWind plugin APIs (bot owner only)")
    async def plugin_state(interaction: discord.Interaction):
        if not await bot.is_owner(interaction.user):
            await interaction.response.send_message("Permission denied.", ephemeral=True)
            return

        states = plugins()
        await interaction.response.send_message(
            f"**{ctx.plugin_id}** v{ctx.version} is responding.\n"
            f"ServerWind {version()} · Plugin API {ctx.api_version}\n"
            f"Enabled plugins: {sum(states.values())}/{len(states)}\n"
            f"Registered helpers: {len(helpers())}",
            ephemeral=True,
        )

    def cleanup():
        if bot.tree.get_command(plugin_state.name) is plugin_state:
            bot.tree.remove_command(plugin_state.name)

    ctx.on_cleanup(cleanup)
