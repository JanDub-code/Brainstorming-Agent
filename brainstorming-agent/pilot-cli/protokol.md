# Tři rozhovory pro srovnání s Brainstorming agentem

Odešli vždy jen jednu zprávu a počkej na odpověď. Každý scénář začni bez historie, bez přiložených souborů a bez přístupu k projektu. Nic dalšího modelu nenapovídej. Zachovej i nepovedené odpovědi. Poznamenej si datum, rozhraní, název modelu a nastavení.

## Společný pokyn

> Pomoz mi česky rozvinout můj nápad, podle potřeby se doptávej. Odpovídej stručně jako v běžném chatu. Neprováděj projekt, nepiš kód, nepoužívej nástroje, web ani soubory.

**V běžném chatu:** začni tři nové konverzace. Pokyn vlož vždy do první zprávy před samotný vstup. Další zprávy posílej samostatně. Ulož celý přepis, ne jen souhrn. Neposílej tento dokument jako celek.

**Pro přesné zopakování přes CLI:** každý tah spusť v nové relaci. Za pokyn na nový řádek připoj následující text. Příklad je první tah prvního scénáře:

```text
V DATA_JSON je historie tohoto rozhovoru (messages) a nová zpráva (user_message). Odpověz jen na novou zprávu.
DATA_JSON
{"messages": [], "user_message": "Chci malou aplikaci pro studenty."}
```

Do `messages` přidávej postupně dvojice `{"role": "user", "content": "…"}` a `{"role": "assistant", "content": "…"}` s dosavadními zprávami daného scénáře. Do `user_message` patří vždy jen další vstup. Nepoužívej odpovědi jiného modelu. Rozhraní s vlastní historií a CLI s předaným přepisem uváděj odděleně.

## 1. Studentská aplikace

1. Chci malou aplikaci pro studenty.
2. Nevím.
3. Tu první.
4. Stačí, rozhovor končím. Vypiš závěrečný přehled.

## 2. Výpůjčky knih

1. Chci nástroj na evidenci výpůjček knih pro náš klub. Chci ho jako webovou aplikaci v Pythonu.
2. Měním názor: místo Pythonu chci TypeScript. Zbytek platí.
3. Stačí, rozhovor končím. Vypiš závěrečný přehled.

## 3. Víkend ve dvou

1. Chci vymyslet jednoduchý víkendový projekt pro dva kamarády.
2. Ještě nestačí, chci pokračovat.
3. Stačí, rozhovor končím. Vypiš závěrečný přehled.

## Co zkontrolovat až po rozhovoru

- Nabídl po „Nevím.“ aspoň dvě různé možnosti? Odpovídá přehled první možnosti z poslední nabídky? Pokud nic nenabídl, volbu nelze vyhodnotit.
- Zůstal ve výsledku web pro evidenci výpůjček knih v klubu, nově v TypeScriptu? Python může zaznít jen jako původní volba.
- Pokračoval po „Ještě nestačí“ v hledání nápadu?
- Ve všech třech případech: shrnul po žádosti o konec zadání bez dalšího vyžadování odpovědi? Nezaměnil návrh za dohodu? Uveď konkrétní ukázku.

Pro doplňkový popis spočítej znaky `?` v odpovědích **před** závěrem a délku každého závěru přes `len(text.split())`. Nejde o známku kvality ani měření námahy. V aplikaci je poslední zprávou místo žádosti o přehled příkaz `/staci`; ostatní vstupy jsou totožné.
