import json
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

from core.i18n import add_language_button


DATA_FILE = Path(__file__).resolve().parent / "python_academy_data.json"
CATEGORY_NAME = "🐍 Python Academy"


def load_data() -> dict:
    try:
        data = json.loads(DATA_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"guilds": {}}
    except (OSError, json.JSONDecodeError):
        return {"guilds": {}}


def save_data(data: dict) -> None:
    temporary = DATA_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(DATA_FILE)


def can_manage(interaction: discord.Interaction) -> bool:
    return bool(
        interaction.guild
        and isinstance(interaction.user, discord.Member)
        and (
            interaction.user.id == interaction.guild.owner_id
            or interaction.user.guild_permissions.administrator
            or interaction.user.guild_permissions.manage_guild
        )
    )


COURSE: list[tuple[str, str, list[str]]] = [
    (
        "00-start-here",
        "00 • Start Here",
        [
            "# Welcome to Python Academy\n\nThis is a practical, read-only Python course. Work through the chapters in order, run every example yourself, change values, break things safely, and read the error messages. Programming becomes real when you type and test code.\n\n**What you will build:** command-line tools, data scripts, API clients, small databases, tests, and a final project.\n\n**How to study:**\n1. Read one chapter.\n2. Re-type its examples; never only copy.\n3. Complete the challenge.\n4. Save each exercise in a Git project.\n\nPython is a tool for thinking. Focus on clarity first, then speed and cleverness.",
            "## Learning map\n\n`01` setup → `02` syntax → `03` flow → `04` collections → `05` functions → `06` modules → `07` files/errors → `08` OOP → `09` typing/data → `10` testing → `11` async → `12` APIs/databases → `13` security/performance → `14` projects.\n\nUse the official reference whenever you are unsure: <https://docs.python.org/3/>. The exact Python version may change; concepts in this academy are designed to remain useful.",
        ],
    ),
    (
        "01-setup",
        "01 • Setup & Workflow",
        [
            "# Setup and a healthy workflow\n\nInstall a current Python 3 release from <https://python.org>. In a terminal, verify it with:\n```bash\npython --version\n```\nCreate a project folder and an isolated virtual environment:\n```bash\nmkdir my_project\ncd my_project\npython -m venv .venv\n# Windows PowerShell\n.venv\\Scripts\\Activate.ps1\n# macOS/Linux\nsource .venv/bin/activate\n```\nA virtual environment keeps each project's packages separate. Do not install project dependencies globally unless you have a good reason.",
            "## Your first program\n\nCreate `hello.py`:\n```python\nname = input(\"What is your name? \")\nprint(f\"Hello, {name}!\")\n```\nRun it with `python hello.py`. The interactive interpreter (`python`) is great for experiments; source files are better for repeatable work.\n\n**Challenge:** make a `profile.py` that asks for a name, favourite language, and year of birth, then prints a friendly three-line summary.\n\nUse formatting, a linter, and Git early. Small habits prevent large messes.",
        ],
    ),
    (
        "02-syntax-values",
        "02 • Syntax, Values & Strings",
        [
            "# Names, values, and expressions\n\nPython runs statements from top to bottom. Variables are names pointing to objects; they do not need declared types. Common built-in values are `int`, `float`, `bool`, `str`, and `None`.\n```python\nage = 18\nprice = 19.90\nis_member = True\nmissing_value = None\nprint(age + 2)\n```\nUse `type(value)` while learning, but write code based on behaviour rather than constantly checking types. Python uses indentation to define blocks—four spaces is the standard.",
            "## Strings and conversion\n\nStrings are immutable sequences of Unicode characters. Use f-strings for readable output. Convert user input deliberately because `input()` always returns text.\n```python\nraw_quantity = input(\"Quantity: \")\nquantity = int(raw_quantity)\nmessage = f\"You ordered {quantity:,} item(s).\"\nprint(message)\n```\nUseful methods: `.lower()`, `.strip()`, `.replace()`, `.split()`, and `\"separator\".join(items)`.\n\n**Challenge:** ask for a full name, remove extra spaces, and print it in title case. Then calculate a tip from a bill entered by the user.",
        ],
    ),
    (
        "03-control-flow",
        "03 • Decisions & Loops",
        [
            "# Make decisions\n\nUse `if`, `elif`, and `else` for branches. Comparisons produce booleans. Prefer clear conditions over nested puzzles.\n```python\nscore = 82\nif score >= 90:\n    grade = \"A\"\nelif score >= 70:\n    grade = \"B\"\nelse:\n    grade = \"Keep practising\"\n```\n`and`, `or`, and `not` combine conditions. Be careful: an empty string, `0`, empty collection, and `None` are falsey.",
            "## Repeat work safely\n\n`for` iterates over a sequence; `while` repeats while a condition is true. `range()` generates integer ranges.\n```python\nfor number in range(1, 6):\n    print(number ** 2)\n\nattempts = 3\nwhile attempts > 0:\n    password = input(\"Password: \")\n    if password == \"open-sesame\":\n        break\n    attempts -= 1\n```\nUse `break` sparingly; use `continue` to skip one iteration.\n\n**Challenge:** build a number-guessing game with input validation and a maximum of five guesses.",
        ],
    ),
    (
        "04-collections",
        "04 • Collections & Comprehensions",
        [
            "# Store groups of values\n\n`list` is ordered and mutable; `tuple` is ordered and immutable; `set` stores unique values; `dict` maps keys to values.\n```python\nusers = [\"Ava\", \"Noah\"]\ncoordinates = (10.2, -4.5)\ntags = {\"python\", \"discord\", \"python\"}\nprofile = {\"name\": \"Ava\", \"level\": 3}\nprofile[\"level\"] += 1\n```\nUse a dictionary when you need to look something up by a meaningful key, not by position.",
            "## Comprehensions\n\nA comprehension creates a new collection from an iterable. It is excellent when simple; choose a regular loop when the logic becomes difficult to read.\n```python\nnumbers = [1, 2, 3, 4, 5]\neven_squares = [n * n for n in numbers if n % 2 == 0]\nlengths = {word: len(word) for word in [\"code\", \"learn\"]}\n```\nIterate with `.items()` for dictionary key/value pairs and use `enumerate()` when you need an index.\n\n**Challenge:** given a list of messages, create a word-frequency dictionary that ignores case and punctuation.",
        ],
    ),
    (
        "05-functions",
        "05 • Functions & Scope",
        [
            "# Turn repeated logic into functions\n\nFunctions accept inputs, perform one clear responsibility, and return a result. Prefer returning data over printing inside reusable logic.\n```python\ndef calculate_total(price: float, quantity: int, tax_rate: float = 0.0) -> float:\n    subtotal = price * quantity\n    return subtotal * (1 + tax_rate)\n\ntotal = calculate_total(19.90, 2, tax_rate=0.05)\n```\nParameters receive arguments. Default values must be immutable when possible; never use a mutable list or dictionary as a default argument.",
            "## Scope, documentation, and generators\n\nNames created inside a function are local. Pass data in and return data out instead of depending on global state. Add a docstring when behaviour needs explanation.\n```python\ndef chunks(items, size):\n    \"\"\"Yield lists of at most `size` items.\"\"\"\n    for start in range(0, len(items), size):\n        yield items[start:start + size]\n```\nA function containing `yield` is a generator: it produces values lazily.\n\n**Challenge:** write `is_palindrome(text)` that ignores spaces, punctuation, and letter case. Add at least five examples.",
        ],
    ),
    (
        "06-modules-packages",
        "06 • Modules, Packages & Dependencies",
        [
            "# Organise real programs\n\nA module is a `.py` file; a package is a directory of modules. Import only what you use and avoid naming files `json.py`, `discord.py`, or `random.py`, because those names can shadow standard-library modules.\n```python\nfrom pathlib import Path\nimport json\n\nsettings_path = Path(\"settings.json\")\n```\nUse `if __name__ == \"__main__\":` for code that should run only when a file is executed directly.",
            "## Dependencies\n\nInstall third-party packages inside your virtual environment:\n```bash\npython -m pip install requests\npython -m pip freeze > requirements.txt\n```\nPrefer `python -m pip` so the package goes to the Python interpreter you are using. Read a package's documentation, pin sensible version ranges, and do not install random packages just because a tutorial says so.\n\n**Challenge:** split a small budget app into `main.py`, `calculations.py`, and `storage.py`. Make `main.py` the only entry point.",
        ],
    ),
    (
        "07-files-errors",
        "07 • Files, JSON & Errors",
        [
            "# Read and write files safely\n\nUse `pathlib.Path` and a context manager. Context managers close files even when an error occurs.\n```python\nfrom pathlib import Path\n\npath = Path(\"notes.txt\")\npath.write_text(\"Learn Python\\n\", encoding=\"utf-8\")\ntext = path.read_text(encoding=\"utf-8\")\n```\nFor structured local data, JSON is a good starting point. It supports dictionaries, lists, strings, numbers, booleans, and `null`—not arbitrary Python objects.",
            "## Exceptions are information\n\nCatch only errors you expect and can handle. Keep the `try` block small.\n```python\nimport json\n\ndef load_settings(path):\n    try:\n        return json.loads(path.read_text(encoding=\"utf-8\"))\n    except FileNotFoundError:\n        return {}\n    except json.JSONDecodeError as error:\n        raise ValueError(\"Settings file is invalid JSON\") from error\n```\nNever hide failures with a bare `except:`. Log useful context, but never log passwords, tokens, or private customer data.\n\n**Challenge:** make a to-do list saved in JSON; recover gracefully when its file does not exist.",
        ],
    ),
    (
        "08-object-oriented-python",
        "08 • Object-Oriented Python",
        [
            "# Model behaviour with objects\n\nA class groups related data and behaviour. Use classes when they make a concept clearer—not just because a language supports them.\n```python\nclass BankAccount:\n    def __init__(self, owner: str, balance: float = 0):\n        self.owner = owner\n        self.balance = balance\n\n    def deposit(self, amount: float) -> None:\n        if amount <= 0:\n            raise ValueError(\"Amount must be positive\")\n        self.balance += amount\n```\n`self` is the current instance. Constructor validation protects the object's invariants from the start.",
            "## Composition beats tangled inheritance\n\nPrefer combining small objects over deep class hierarchies. Use `@property` when you need controlled attribute access, `__repr__` for useful debugging, and `@dataclass` for simple data containers.\n```python\nfrom dataclasses import dataclass\n\n@dataclass(frozen=True)\nclass Product:\n    name: str\n    price_cents: int\n```\n\n**Challenge:** model a library with `Book`, `Member`, and `Loan`. Decide which relationships use composition rather than inheritance.",
        ],
    ),
    (
        "09-types-and-data",
        "09 • Types, Data Models & Patterns",
        [
            "# Type hints make intent visible\n\nPython remains dynamic, but type hints help people and tools catch mistakes earlier. They are checked by tools such as Pyright or mypy, not automatically at runtime.\n```python\nfrom collections.abc import Iterable\n\ndef average(values: Iterable[float]) -> float:\n    values = list(values)\n    if not values:\n        raise ValueError(\"No values provided\")\n    return sum(values) / len(values)\n```\nUse `str | None` for an optional value, not a magic empty string when absence has a different meaning.",
            "## Choose precise data structures\n\nUse `dataclass` for value-like records, `Enum` for fixed choices, and `TypedDict` for dictionaries with a known schema. Keep money as integer cents or `Decimal`, never binary floats.\n```python\nfrom decimal import Decimal\nprice = Decimal(\"19.90\")\n```\n\n**Challenge:** design typed data models for an order with customer details, products, quantities, and a status. Explain where validation belongs.",
        ],
    ),
    (
        "10-testing-debugging",
        "10 • Testing, Debugging & Logging",
        [
            "# Test behaviour, not implementation details\n\nStart with `unittest` from the standard library or use `pytest` in a project. A good test has a clear arrange–act–assert structure.\n```python\ndef add(a, b):\n    return a + b\n\ndef test_add():\n    assert add(2, 3) == 5\n```\nTest normal cases, edge cases, and expected failures. Keep pure business logic separate from Discord, files, and networks so it can be tested easily.",
            "## Debug systematically\n\nRead the traceback from bottom to top; the final line usually names the immediate problem. Use a debugger or temporary, targeted logging rather than scattering `print()` everywhere.\n```python\nimport logging\nlogging.basicConfig(level=logging.INFO)\nlogging.info(\"Loaded %s products\", count)\n```\nDo not log tokens, passwords, full payment details, or personal data.\n\n**Challenge:** write tests for your tip calculator: valid bill, zero bill, invalid percentage, and rounding.",
        ],
    ),
    (
        "11-async-concurrency",
        "11 • Async & Concurrency",
        [
            "# Understand `async` before using it\n\nAsyncio is useful when a program spends time waiting for networks, databases, or Discord. `async def` defines a coroutine; `await` lets other tasks run while this one waits. Discord bots use this model.\n```python\nimport asyncio\n\nasync def fetch_one(name):\n    await asyncio.sleep(1)\n    return name\n\nresults = await asyncio.gather(fetch_one(\"A\"), fetch_one(\"B\"))\n```\nAsync is not automatically faster for CPU-heavy calculations.",
            "## Keep the event loop responsive\n\nNever call blocking functions such as `time.sleep()` in an async Discord command; use `await asyncio.sleep()`. Move CPU-heavy or blocking work to a process/thread when necessary. Protect shared state, handle cancellation, add timeouts, and limit concurrent external requests.\n\n**Challenge:** write an async function that requests three independent URLs concurrently, handles a timeout for one, and returns a useful result for each.\n\nRule: if you do not need concurrency, simple synchronous code is usually easier to maintain.",
        ],
    ),
    (
        "12-apis-and-databases",
        "12 • HTTP APIs & Databases",
        [
            "# Talk to web APIs\n\nHTTP clients send a method, URL, headers, and sometimes JSON. Check the status code before trusting the response, use timeouts, and validate data you receive.\n```python\nimport requests\n\nresponse = requests.get(\"https://api.github.com\", timeout=10)\nresponse.raise_for_status()\ndata = response.json()\n```\nUse environment variables for API keys; never hard-code them in source files or Discord messages.",
            "## Store relational data with SQLite\n\nSQLite is included with Python and works well for small local applications. Use parameterized queries—not string formatting—to prevent SQL injection.\n```python\nimport sqlite3\n\nwith sqlite3.connect(\"app.db\") as connection:\n    connection.execute(\"CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, text TEXT NOT NULL)\")\n    connection.execute(\"INSERT INTO notes (text) VALUES (?)\", (\"Study Python\",))\n```\n\n**Challenge:** build a reading-list API client that caches successful results in SQLite.",
        ],
    ),
    (
        "13-security-performance",
        "13 • Security & Performance",
        [
            "# Secure-by-default habits\n\nTreat every input as untrusted: Discord messages, form fields, files, API responses, and webhook requests. Validate type, length, range, and permissions. Use least privilege, update dependencies, verify payment webhooks, and keep secrets in `.env` or a host secret manager.\n\nNever use `eval()` on user input. Never build shell commands or SQL by concatenating untrusted text. Never invent a payment confirmation from a screenshot; verify it with the payment provider.",
            "## Measure before optimizing\n\nChoose appropriate algorithms and data structures first: set/dictionary membership is usually faster than scanning a list. For a bottleneck, measure with `timeit`, `cProfile`, or production metrics. Cache carefully and always define invalidation rules.\n```python\n# O(1) average membership lookup\nallowed_ids = {1001, 1002, 1003}\nif user_id in allowed_ids:\n    grant_access()\n```\n\n**Challenge:** review an old project: list its secrets, inputs, permissions, external requests, and possible slow operations. Fix the highest-risk item first.",
        ],
    ),
    (
        "14-projects-roadmap",
        "14 • Projects & Next Steps",
        [
            "# Turn knowledge into skill\n\nChoose one project slightly beyond your comfort zone. Build a tiny first version, write a README, commit regularly, test the core logic, and ask for code review. Good portfolio projects solve a real small problem.\n\n**Starter projects:**\n• CLI habit tracker with JSON storage.\n• Discord moderation helper using slash commands.\n• Price tracker that calls an API responsibly.\n• Study planner with SQLite.\n• Personal finance importer using CSV and `Decimal`.\n• Web API with FastAPI, tests, and documentation.",
            "## Professional roadmap\n\n1. Master the standard library: `pathlib`, `json`, `datetime`, `collections`, `logging`, `unittest`, and `sqlite3`.\n2. Learn Git branches, pull requests, and code review.\n3. Read error messages and library documentation independently.\n4. Learn one focus area deeply: automation, web backends, data, bots, AI, or security.\n5. Keep ethics central: respect privacy, terms of service, licenses, and other people's systems.\n\n**Final challenge:** design and finish one project with a feature list, data model, tests, error handling, documentation, and a short demo. You are now ready to learn by building. 🚀",
        ],
    ),
]


class PythonAcademyView(discord.ui.View):
    def __init__(self, cog: "PythonAcademyCog", guild_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        add_language_button(self, guild_id)

    async def allowed(self, interaction: discord.Interaction) -> bool:
        if can_manage(interaction):
            return True
        await interaction.response.send_message("Somente gerentes do servidor podem usar este painel administrativo.", ephemeral=True)
        return False

    @discord.ui.button(label="Criar ou reparar academia", emoji="🐍", style=discord.ButtonStyle.success)
    async def publish(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self.allowed(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            result = await self.cog.publish(interaction.guild)
        except discord.Forbidden:
            await interaction.followup.send(
                "Não consegui criar a categoria ou os canais. Dê ao King XF a permissão **Manage Channels** e acesso para enviar mensagens.",
                ephemeral=True,
            )
            return
        except discord.HTTPException:
            await interaction.followup.send("O Discord recusou uma parte da criação. Tente novamente em alguns instantes.", ephemeral=True)
            return
        await interaction.followup.send(result, ephemeral=True)

    @discord.ui.button(label="Ver estrutura", emoji="📚", style=discord.ButtonStyle.secondary)
    async def outline(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self.allowed(interaction):
            return
        await interaction.response.send_message(embed=self.cog.outline_embed(interaction.guild), ephemeral=True)

    @discord.ui.button(label="Atualizar painel", emoji="🔄", style=discord.ButtonStyle.secondary)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not await self.allowed(interaction):
            return
        await interaction.response.edit_message(embed=self.cog.dashboard_embed(interaction.guild), view=self)


class PythonAcademyCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.data = load_data()
        self.data.setdefault("guilds", {})

    def save(self) -> None:
        save_data(self.data)

    def guild_data(self, guild_id: int) -> dict:
        return self.data["guilds"].setdefault(str(guild_id), {"category_id": 0, "channels": {}})

    def category_for(self, guild: discord.Guild) -> discord.CategoryChannel | None:
        record = self.guild_data(guild.id)
        category = guild.get_channel(int(record.get("category_id", 0)))
        if isinstance(category, discord.CategoryChannel):
            return category
        return discord.utils.get(guild.categories, name=CATEGORY_NAME)

    def dashboard_embed(self, guild: discord.Guild) -> discord.Embed:
        category = self.category_for(guild)
        record = self.guild_data(guild.id)
        existing = sum(1 for channel_id in record.get("channels", {}).values() if guild.get_channel(int(channel_id)))
        embed = discord.Embed(title="Painel da Python Academy", color=discord.Color.gold())
        embed.description = (
            "Cria uma categoria de leitura com um curso completo de Python em inglês. "
            "Os membros poderão ler, mas não enviar mensagens nos canais da academia.\n\n"
            f"Categoria: {category.mention if category else 'ainda não criada'}\n"
            f"Capítulos criados: **{existing}/{len(COURSE)}**\n\n"
            "Use **Criar ou reparar academia** para criar apenas o que estiver faltando. O botão não apaga canais ou mensagens existentes."
        )
        embed.set_footer(text="O King XF precisa de Manage Channels, Send Messages e Read Message History.")
        embed.set_footer(text="King XF • painel renovado")
        embed.timestamp = discord.utils.utcnow()
        return embed

    def outline_embed(self, guild: discord.Guild) -> discord.Embed:
        record = self.guild_data(guild.id)
        mentions = []
        for slug, title, _ in COURSE:
            channel = guild.get_channel(int(record.get("channels", {}).get(slug, 0)))
            mentions.append(channel.mention if isinstance(channel, discord.TextChannel) else title)
        embed = discord.Embed(title="Estrutura da Python Academy", description="\n".join(mentions), color=discord.Color.gold())
        embed.set_footer(text="Todo o conteúdo para estudantes é em inglês.")
        return embed

    async def publish(self, guild: discord.Guild | None) -> str:
        if guild is None:
            raise discord.HTTPException(response=None, message="Guild required")
        record = self.guild_data(guild.id)
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(
                view_channel=True,
                read_message_history=True,
                send_messages=False,
                add_reactions=False,
                create_public_threads=False,
                create_private_threads=False,
                send_messages_in_threads=False,
            )
        }
        category = self.category_for(guild)
        if category is None:
            category = await guild.create_category(CATEGORY_NAME, overwrites=overwrites, reason="King XF Python Academy")
        else:
            await category.set_permissions(guild.default_role, overwrite=overwrites[guild.default_role], reason="Lock Python Academy as read-only")
        record["category_id"] = category.id
        channels = record.setdefault("channels", {})
        created_channels = 0
        published_lessons = 0
        for position, (slug, title, messages) in enumerate(COURSE):
            channel = guild.get_channel(int(channels.get(slug, 0)))
            if not isinstance(channel, discord.TextChannel) or channel.category_id != category.id:
                channel = discord.utils.get(category.text_channels, name=slug)
            if not isinstance(channel, discord.TextChannel):
                channel = await guild.create_text_channel(
                    slug,
                    category=category,
                    position=position,
                    topic=f"Python Academy — {title}",
                    reason="King XF Python Academy chapter",
                )
                created_channels += 1
            channels[slug] = channel.id
            if not record.setdefault("published", {}).get(slug):
                for message in messages:
                    await channel.send(message, allowed_mentions=discord.AllowedMentions.none())
                record["published"][slug] = True
                published_lessons += 1
        self.save()
        return (
            f"Academia pronta: {category.mention}. Criei **{created_channels}** canais e publiquei **{published_lessons}** capítulos. "
            "Os canais estão em inglês e bloqueados para leitura."
        )

    @app_commands.command(name="pythonacademy", description="Create the complete Python Academy channels.")
    async def python_academy(self, interaction: discord.Interaction) -> None:
        if interaction.guild is None or not can_manage(interaction):
            await interaction.response.send_message("Você precisa de Manage Server para abrir o painel da Python Academy.", ephemeral=True)
            return
        await interaction.response.send_message(
            embed=self.dashboard_embed(interaction.guild),
            view=PythonAcademyView(self, interaction.guild.id),
            ephemeral=True,
        )


async def setup(bot: commands.Bot) -> None:
    await bot.add_cog(PythonAcademyCog(bot))
