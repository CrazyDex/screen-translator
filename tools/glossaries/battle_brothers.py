"""Исходник словаря: python tools/glossaries/battle_brothers.py — пересобирает JSON в screen_translator/glossaries/."""
import json
T = {}
GROUPS = []
def add(d):
    GROUPS.append(d); T.update(d)
# Характеристики и интерфейс
add({
"Hitpoints":"Здоровье","Hit Points":"Здоровье","Fatigue":"Усталость","Maximum Fatigue":"Макс. усталость","Max Fatigue":"Макс. усталость",
"Resolve":"Решимость","Initiative":"Инициатива","Melee Skill":"Навык ближнего боя","Ranged Skill":"Навык дальнего боя",
"Melee Defense":"Защита в ближнем бою","Ranged Defense":"Защита от дальних атак","Melee Defence":"Защита в ближнем бою","Ranged Defence":"Защита от дальних атак",
"Action Points":"Очки действий","Vision":"Обзор","Morale":"Боевой дух","Head Armor":"Броня головы","Body Armor":"Броня тела",
"Armor Damage":"Урон броне","Armor Penetration":"Пробитие брони","Damage Ignores Armor":"Урон сквозь броню","Daily Wage":"Дневное жалованье",
"Wage":"Жалованье","Food":"Еда","Provisions":"Провизия","Tools and Supplies":"Инструменты и припасы","Medical Supplies":"Медикаменты",
"Ammunition":"Боеприпасы","Crowns":"Кроны","crowns":"кроны","Renown":"Известность","Business Reputation":"Деловая репутация",
"Relations":"Отношения","Moral Reputation":"Моральная репутация","Stash":"Обоз","Perks":"Перки","Perk":"Перк","Perk Points":"Очки перков",
"Traits":"Черты","Trait":"Черта","Background":"Происхождение","Injuries":"Ранения","Status Effects":"Состояния",
"Start Battle":"Начать бой","Place item in bag":"Положить в сумку","Place item in stash":"Положить в обоз","Bag":"Сумка","Bags":"Сумки",
"Retinue":"Свита","Company Ledger":"Книга отряда","Obituary":"Некрологи","Contracts":"Контракты","Contract":"Контракт",
"Ambition":"Цель отряда","Ambitions":"Цели отряда","Formation":"Строй","Reserves":"Запас","Roster":"Состав отряда",
"The Battle":"Битва","Objectives":"Цели","Payment":"Оплата","Advance Payment":"Аванс","Negotiate":"Торговаться","Hire Mercenary":"Нанять наёмника",
"Tryout":"Испытание","Try out":"Испытать","Recruit":"Нанять","Recruits":"Новобранцы","Brothers":"Братья","Battle Brothers":"Боевые братья",
"Mercenary Company":"Отряд наёмников","Company":"Отряд","Camp":"Лагерь","Set Camp":"Разбить лагерь","Break Camp":"Свернуть лагерь",
"Marketplace":"Рынок","Weaponsmith":"Оружейник","Armorer":"Бронник","Fletcher":"Мастер луков","Tavern":"Таверна","Temple":"Храм",
"Training Hall":"Тренировочный зал","Barber":"Цирюльник","Kennel":"Псарня","Taxidermist":"Таксидермист","Arena":"Арена",
"Harbor":"Порт","Port":"Порт","Alchemist":"Алхимик","Town Hall":"Ратуша","Village Hall":"Дом старосты","Castle":"Замок",
"Keep":"Крепость","Fortress":"Крепость","Fort":"Форт","Village":"Деревня","Town":"Город","City":"Город","Citadel":"Цитадель",
"Noble House":"Знатный дом","City State":"Город-государство","Faction":"Фракция","Friendly":"Дружелюбные","Hostile":"Враждебные",
"Allied":"Союзники","Neutral":"Нейтральные","Unfriendly":"Недружелюбные","Cold":"Холодные",
"Confident":"Уверен","Steady":"Стойкий","Wavering":"Колеблется","Breaking":"Сломлен","Fleeing":"Бежит",
"Turn Order":"Очерёдность ходов","Round":"Раунд","End Turn":"Завершить ход","Wait Turn":"Ждать хода","Wait":"Ждать",
"Retreat":"Отступить","Auto Retreat":"Отступить всем","Flee":"Бежать","Loot":"Добыча","Take All":"Забрать всё",
"Battle Report":"Итоги боя","Veteran Level":"Уровень ветерана","Level Up":"Новый уровень",
"Head":"Голова","Body":"Тело","Mainhand":"Основная рука","Offhand":"Вторая рука","Accessory":"Аксессуар",
"Two-Handed":"Двуручное","One-Handed":"Одноручное","Range":"Дальность","Chance to hit":"Шанс попадания",
"Chance to hit the head":"Шанс попасть в голову","Ammo":"Боеприпасы","Uses":"Применений","Durability":"Прочность",
"Condition":"Состояние","Ready":"Готов","Wounded":"Ранен","Dead":"Мёртв","Killed":"Убит","Fallen":"Павшие",
"Repair Items":"Чинить снаряжение","Repair All":"Чинить всё","Sort Items":"Сортировать",
"Travel":"Отправиться","Enter Town":"Войти в город","Attack!":"Атаковать!","Leave":"Уйти","Leave Town":"Покинуть город",
})
# Перки
add({
"Fast Adaptation":"Быстрая адаптация","Crippling Strikes":"Калечащие удары","Colossus":"Колосс","Nine Lives":"Девять жизней",
"Bags and Belts":"Сумки и пояса","Pathfinder":"Следопыт","Adrenaline":"Адреналин","Recover":"Отдышаться","Student":"Ученик",
"Executioner":"Палач","Bullseye":"В яблочко","Dodge":"Уклонение","Fortified Mind":"Крепкий разум","Resilient":"Стойкость",
"Steel Brow":"Стальной лоб","Quick Hands":"Ловкие руки","Gifted":"Одарённый","Backstabber":"Удар в спину","Anticipation":"Предвидение",
"Shield Expert":"Мастер щита","Brawny":"Крепыш","Relentless":"Неутомимый","Rotation":"Смена позиций","Rally the Troops":"Сплотить войска",
"Taunt":"Провокация","Mace Mastery":"Мастерство булавы","Flail Mastery":"Мастерство цепа","Hammer Mastery":"Мастерство молота",
"Axe Mastery":"Мастерство топора","Cleaver Mastery":"Мастерство тесака","Sword Mastery":"Мастерство меча","Dagger Mastery":"Мастерство кинжала",
"Polearm Mastery":"Мастерство древкового оружия","Spear Mastery":"Мастерство копья","Crossbow and Firearms Mastery":"Мастерство арбалетов и огнестрела",
"Bow Mastery":"Мастерство лука","Throwing Mastery":"Мастерство метания","Reach Advantage":"Преимущество длины","Overwhelm":"Подавление",
"Lone Wolf":"Одинокий волк","Underdog":"Аутсайдер","Footwork":"Работа ног","Berserk":"Берсерк","Head Hunter":"Охотник за головами",
"Nimble":"Проворство","Battle Forged":"Закалённый в боях","Fearsome":"Устрашающий","Duelist":"Дуэлянт","Killing Frenzy":"Жажда убийства",
"Indomitable":"Несгибаемый",
})
# Черты
add({
"Addict":"Зависимый","Ailing":"Хворый","Asthmatic":"Астматик","Athletic":"Атлетичный","Bleeder":"Кровоточащий","Bloodthirsty":"Кровожадный",
"Brave":"Храбрый","Bright":"Сообразительный","Brute":"Громила","Clubfooted":"Косолапый","Clumsy":"Неуклюжий","Cocky":"Самоуверенный",
"Craven":"Трусливый","Dastard":"Малодушный","Deathwish":"Ищущий смерти","Determined":"Целеустремлённый","Dexterous":"Ловкий",
"Disloyal":"Неверный","Drunkard":"Пьяница","Dumb":"Тупой","Eagle Eyes":"Орлиный глаз","Fainthearted":"Робкий","Fat":"Толстый",
"Fear of Beasts":"Страх перед зверями","Fear of Greenskins":"Страх перед зеленокожими","Fear of Undead":"Страх перед нежитью",
"Fearless":"Бесстрашный","Fragile":"Хрупкий","Gluttonous":"Обжора","Greedy":"Жадный","Hate for Beasts":"Ненависть к зверям",
"Hate for Greenskins":"Ненависть к зеленокожим","Hate for Undead":"Ненависть к нежити","Hesitant":"Нерешительный","Huge":"Огромный",
"Impatient":"Нетерпеливый","Insecure":"Неуверенный","Iron Jaw":"Железная челюсть","Iron Lungs":"Железные лёгкие","Irrational":"Иррациональный",
"Loyal":"Верный","Lucky":"Везучий","Mad":"Безумный","Night Blind":"Куриная слепота","Night Owl":"Сова","Old":"Старый","Optimist":"Оптимист",
"Paranoid":"Параноик","Pessimist":"Пессимист","Quick":"Быстрый","Short Sighted":"Близорукий","Spartan":"Спартанец","Strong":"Сильный",
"Superstitious":"Суеверный","Sure Footing":"Твёрдая поступь","Survivor":"Выживший","Swift":"Стремительный","Team Player":"Командный игрок",
"Tiny":"Мелкий","Tough":"Крепкий","Weasel":"Изворотливый","Arena Fighter":"Боец арены","Arena Veteran":"Ветеран арены","Pit Fighter":"Ямный боец",
"Player Character":"Персонаж игрока",
})
# Ранения
add({
"Brain Damage":"Повреждение мозга","Broken Arm":"Сломанная рука","Broken Elbow Joint":"Сломанный локоть","Broken Knee":"Сломанное колено",
"Broken Leg":"Сломанная нога","Broken Nose":"Сломанный нос","Broken Ribs":"Сломанные рёбра","Bruised Leg":"Ушибленная нога",
"Burnt Face":"Обожжённое лицо","Burnt Hands":"Обожжённые руки","Burnt Leg":"Обожжённая нога","Crushed Finger":"Раздробленный палец",
"Crushed Windpipe":"Раздавленная трахея","Cut Achilles Tendon":"Перерезанное ахиллово сухожилие","Cut Arm":"Порезанная рука",
"Cut Arm Sinew":"Перерезанное сухожилие руки","Cut Artery":"Перерезанная артерия","Cut Leg Muscles":"Перерезанные мышцы ноги",
"Cut Neck Vein":"Перерезанная шейная вена","Deep Abdominal Cut":"Глубокий порез живота","Deep Chest Cut":"Глубокий порез груди",
"Deep Face Cut":"Глубокий порез лица","Dislocated Shoulder":"Вывихнутое плечо","Exposed Ribs":"Обнажённые рёбра","Fractured Elbow":"Трещина в локте",
"Fractured Hand":"Трещина в кисти","Fractured Ribs":"Трещины в рёбрах","Fractured Skull":"Трещина в черепе","Grazed Eye Socket":"Задетая глазница",
"Grazed Kidney":"Задетая почка","Grazed Neck":"Задетая шея","Infected Wound":"Заражённая рана","Inhaled Flames":"Ожог дыхательных путей",
"Injured Knee Cap":"Повреждённая коленная чашечка","Injured Shoulder":"Травма плеча","Maimed Foot":"Изувеченная стопа","Missing Ear":"Нет уха",
"Missing Eye":"Нет глаза","Missing Finger":"Нет пальца","Missing Nose":"Нет носа","Partly Collapsed Lung":"Частично спавшееся лёгкое",
"Pierced Arm Muscles":"Пробитые мышцы руки","Pierced Cheek":"Пробитая щека","Pierced Chest":"Пробитая грудь","Pierced Hand":"Пробитая кисть",
"Pierced Leg Muscles":"Пробитые мышцы ноги","Pierced Lung":"Пробитое лёгкое","Pierced Side":"Пробитый бок","Ripped Ear":"Разорванное ухо",
"Severe Concussion":"Тяжёлое сотрясение","Sick":"Болен","Smashed Hand":"Раздробленная кисть","Split Hand":"Рассечённая кисть",
"Split Nose":"Рассечённый нос","Split Shoulder":"Рассечённое плечо","Sprained Ankle":"Растяжение лодыжки","Stabbed Guts":"Колотая рана живота",
"Traumatized":"Травмирован","Weakened Heart":"Слабое сердце","Permanent Injuries":"Неизлечимые ранения","Temporary Injuries":"Временные ранения",
})
# Состояния
add({
"Afraid":"Напуган","Bleeding":"Кровотечение","Charmed":"Очарован","Chilled":"Озноб","Dazed":"Ошеломлён","Disarmed":"Обезоружен",
"Distracted":"Отвлечён","Double Grip":"Двойной хват","Drunk":"Пьян","Entangled":"Опутан","Exhausted":"Измотан","For the company!":"За отряд!",
"Hangover":"Похмелье","Hidden":"Скрыт","Horrified":"В ужасе","Immune to Poison":"Невосприимчив к яду","Iron Will":"Железная воля",
"Night Vision":"Ночное зрение","Nighttime":"Ночь","On Fire":"Горит","Overwhelmed":"Подавлен","Poisoned":"Отравлен","Possessed":"Одержим",
"Rallied":"Воодушевлён","Shellshocked":"Контужен","Sleeping":"Спит","Staggered":"Пошатнулся","Stunned":"Оглушён","Swamp":"Болото",
"Swarm of Insects":"Рой насекомых","Trapped in Net":"Пойман в сеть","Trapped in Vines":"Опутан лозой","Trapped in Web":"Пойман в паутину",
"Withered":"Иссушён","Inspired by Nearby Leader":"Воодушевлён командиром рядом","Heightened Reflexes":"Обострённые рефлексы",
})
# Враги и существа
add({
"Alp":"Альп","Ancient Auxiliary":"Древний вспомогательный","Ancient Dead":"Древние мертвецы","Ancient Honor Guard":"Древний почётный страж",
"Ancient Legionary":"Древний легионер","Ancient Priest":"Древний жрец","Arbalester":"Арбалетчик","Armed Peasant":"Вооружённый крестьянин",
"Armored Unhold":"Бронированный унхольд","Armored Wiederganger":"Бронированный видергангер","Barbarian Beastmaster":"Варвар-укротитель",
"Barbarian Chosen":"Избранный варваров","Barbarian Drummer":"Варвар-барабанщик","Barbarian King":"Король варваров","Barbarian Madman":"Варвар-безумец",
"Barbarian Reaver":"Варвар-налётчик","Barbarian Thrall":"Варвар-раб","Billman":"Алебардщик","Blade Dancer":"Танцующий с клинками",
"Bog Unhold":"Болотный унхольд","Bounty Hunter":"Охотник за головами","Brigand Leader":"Главарь разбойников","Brigand Marauder":"Разбойник-мародёр",
"Brigand Marksman":"Разбойник-стрелок","Brigand Poacher":"Разбойник-браконьер","Brigand Raider":"Разбойник-налётчик","Brigand Thug":"Разбойник-громила",
"Brigands":"Разбойники","Brigand":"Разбойник","Caravan Guard":"Охранник каравана","Conscript":"Призывник","Cultist":"Культист","Desert Stalker":"Пустынный ловчий",
"Direwolf":"Лютоволк","Frenzied Direwolf":"Бешеный лютоволк","Engineer":"Инженер","Fallen Hero":"Павший герой","Flesh Golem":"Голем из плоти",
"Footman":"Пехотинец","Frost Unhold":"Морозный унхольд","Geist":"Призрак","Goblin Ambusher":"Гоблин-засадник","Goblin Overseer":"Гоблин-надсмотрщик",
"Goblin Shaman":"Гоблин-шаман","Goblin Skirmisher":"Гоблин-застрельщик","Goblin Wolfrider":"Гоблин-волчий всадник","Goblin":"Гоблин","Goblins":"Гоблины",
"Greenskins":"Зеленокожие","Greenskin":"Зеленокожий","Gunner":"Стрелок","Hexe":"Ведьма","Hyena":"Гиена","Frenzied Hyena":"Бешеная гиена",
"Irrlicht":"Блуждающий огонёк","Knight":"Рыцарь","Hedge Knight":"Странствующий рыцарь","Kraken":"Кракен","Lindwurm":"Линдворм",
"Man at Arms":"Латник","Master Archer":"Мастер-лучник","Mercenary":"Наёмник","Mercenaries":"Наёмники","Militia":"Ополчение",
"Militia Captain":"Капитан ополчения","Militia Veteran":"Ветеран ополчения","Nachzehrer":"Нахцерер","Necromancer":"Некромант",
"Necrosavant":"Некросавант","Nomad Archer":"Кочевник-лучник","Nomad Cutthroat":"Кочевник-головорез","Nomad Leader":"Вожак кочевников",
"Nomad Outlaw":"Кочевник-изгой","Nomad Slinger":"Кочевник-пращник","Nomads":"Кочевники","Nomad":"Кочевник","Officer":"Офицер",
"Orc Berserker":"Орк-берсерк","Orc Warlord":"Орк-военачальник","Orc Warrior":"Орк-воин","Orc Young":"Молодой орк","Orcs":"Орки","Orc":"Орк",
"Peasant":"Крестьянин","Rachegeist":"Рахегайст","Schrat":"Шрат","Sapling":"Росток","Sergeant":"Сержант","Serpent":"Змей",
"Standard Bearer":"Знаменосец","Swordmaster":"Мастер меча","Unhold":"Унхольд","Undead":"Нежить","Wardog":"Боевой пёс","Warhound":"Боевая гончая",
"Webknecht":"Паук-веберкнехт","Wiederganger":"Видергангер","Wolf":"Волк","Zombie":"Зомби","Ghoul":"Гуль","Beasts":"Звери",
"Noble Houses":"Знатные дома","City States":"Города-государства","Barbarians":"Варвары","Barbarian":"Варвар",
})
# Происхождения (backgrounds)
add({
"Adventurous Noble":"Дворянин-авантюрист","Anatomist":"Анатом","Apprentice":"Подмастерье","Assassin":"Убийца","Bastard":"Бастард",
"Beast Slayer":"Истребитель чудовищ","Beggar":"Нищий","Belly Dancer":"Танцовщица","Bowyer":"Лучный мастер","Brawler":"Драчун",
"Butcher":"Мясник","Caravan Hand":"Работник каравана","Companion":"Спутник","Cripple":"Калека","Crusader":"Крестоносец",
"Daytaler":"Подёнщик","Deserter":"Дезертир","Disowned Noble":"Изгнанный дворянин","Eunuch":"Евнух","Farmhand":"Батрак",
"Fisherman":"Рыбак","Flagellant":"Флагеллант","Gambler":"Игрок","Gladiator":"Гладиатор","Gravedigger":"Могильщик","Graverobber":"Расхититель могил",
"Historian":"Историк","Houndmaster":"Псарь","Hunter":"Охотник","Indebted":"Должник","Juggler":"Жонглёр","Killer on the Run":"Беглый убийца",
"Lumberjack":"Лесоруб","Manhunter":"Ловец людей","Mason":"Каменщик","Messenger":"Гонец","Miller":"Мельник","Miner":"Шахтёр",
"Minstrel":"Менестрель","Monk":"Монах","Oathtaker":"Присягнувший","Peddler":"Коробейник","Pimp":"Сутенёр","Poacher":"Браконьер",
"Raider":"Налётчик","Ratcatcher":"Крысолов","Refugee":"Беженец","Retired Soldier":"Отставной солдат","Sellsword":"Наёмный меч",
"Servant":"Слуга","Shepherd":"Пастух","Squire":"Оруженосец","Tailor":"Портной","Thief":"Вор","Vagabond":"Бродяга","Wildman":"Дикарь",
"Witchhunter":"Охотник на ведьм","The Savage":"Дикарь",
})
# Последователи (свита)
add({
"The Agent":"Агент","The Alchemist":"Алхимик","The Blacksmith":"Кузнец","The Bounty Hunter":"Охотник за головами","The Brigand":"Разбойник",
"The Cartographer":"Картограф","The Cook":"Повар","The Drill Sergeant":"Сержант-инструктор","The Lookout":"Дозорный","The Minstrel":"Менестрель",
"The Negotiator":"Переговорщик","The Paymaster":"Казначей","The Quartermaster":"Квартирмейстер","The Recruiter":"Вербовщик",
"The Scavenger":"Мародёр","The Scout":"Разведчик","The Surgeon":"Лекарь","The Trader":"Торговец",
})
# Оружие, щиты, броня (основное)
add({
"Kite Shield":"Каплевидный щит","Heater Shield":"Треугольный щит","Wooden Shield":"Деревянный щит","Buckler":"Баклер","Round Shield":"Круглый щит",
"Tower Shield":"Башенный щит","Old Wooden Shield":"Старый деревянный щит","Worn Kite Shield":"Потёртый каплевидный щит","Metal Heater Shield":"Металлический треугольный щит",
"Heavy Metal Shield":"Тяжёлый металлический щит","Wooden Skirmisher Shield":"Деревянный щит застрельщика","Pavise Shield":"Павеза","Sipar Shield":"Щит сипар",
"Adarga Shield":"Щит адарга","Feral Shield":"Дикарский щит","Lindwurm Shield":"Щит из линдворма","Golden Round Shield":"Золотой круглый щит",
"Dagger":"Кинжал","Knife":"Нож","Rondel Dagger":"Рондель","Shortsword":"Короткий меч","Short Sword":"Короткий меч","Arming Sword":"Рыцарский меч",
"Falchion":"Фальшион","Scimitar":"Скимитар","Shamshir":"Шамшир","Noble Sword":"Благородный меч","Greatsword":"Двуручный меч","Longsword":"Длинный меч",
"Zweihander":"Цвайхендер","Warbrand":"Варбранд","Hatchet":"Топорик","Hand Axe":"Ручной топор","Fighting Axe":"Боевой топор","Greataxe":"Секира",
"Bearded Axe":"Бородовидный топор","Longaxe":"Длинный топор","Woodcutter's Axe":"Топор дровосека","Militia Spear":"Копьё ополченца",
"Boar Spear":"Рогатина","Fighting Spear":"Боевое копьё","Spetum":"Спетум","Pike":"Пика","Billhook":"Билль","Halberd":"Алебарда","Longaxe":"Длинный топор",
"Wooden Stick":"Деревянная палка","Cudgel":"Дубина","Club":"Дубинка","Morning Star":"Моргенштерн","Winged Mace":"Шестопёр","Heavy Mace":"Тяжёлая булава",
"Bludgeon":"Дубина","Flail":"Цеп","Three-Headed Flail":"Трёхглавый цеп","Two-Handed Flail":"Двуручный цеп","Reinforced Wooden Flail":"Укреплённый деревянный цеп",
"Military Pick":"Боевой клевец","Warhammer":"Боевой молот","Two-Handed Hammer":"Двуручный молот","Polehammer":"Древковый молот","Pitchfork":"Вилы",
"Butcher's Cleaver":"Мясницкий тесак","Military Cleaver":"Боевой тесак","Khopesh":"Хопеш","Crypt Cleaver":"Склепный тесак",
"Short Bow":"Короткий лук","Hunting Bow":"Охотничий лук","War Bow":"Боевой лук","Masterwork Bow":"Лук мастера","Light Crossbow":"Лёгкий арбалет",
"Crossbow":"Арбалет","Heavy Crossbow":"Тяжёлый арбалет","Handgonne":"Ручница","Sling":"Праща","Throwing Axe":"Метательный топор",
"Javelin":"Дротик","Javelins":"Дротики","Throwing Spear":"Метательное копьё","Bolas":"Болас","Throwing Net":"Метательная сеть","Net":"Сеть",
"Quiver of Arrows":"Колчан стрел","Quiver of Bolts":"Колчан болтов","Large Quiver of Arrows":"Большой колчан стрел","Large Quiver of Bolts":"Большой колчан болтов",
"Powder Bag":"Мешочек пороха","Large Powder Bag":"Большой мешочек пороха",
"Sackcloth":"Мешковина","Tattered Sackcloth":"Рваная мешковина","Leather Tunic":"Кожаная туника","Linen Tunic":"Льняная туника","Padded Surcoat":"Стёганый сюркот",
"Gambeson":"Гамбезон","Padded Leather":"Стёганая кожа","Leather Lamellar Armor":"Кожаный ламеллярный доспех","Mail Shirt":"Кольчужная рубаха",
"Mail Hauberk":"Кольчужный хауберк","Basic Mail Shirt":"Простая кольчуга","Reinforced Mail Hauberk":"Усиленный хауберк","Scale Armor":"Чешуйчатый доспех",
"Lamellar Harness":"Ламеллярный доспех","Heavy Lamellar Armor":"Тяжёлый ламеллярный доспех","Coat of Plates":"Бригантина","Coat of Scales":"Чешуйчатая куртка",
"Footman's Armor":"Доспех пехотинца","Thick Tunic":"Плотная туника","Monk's Robe":"Монашеская ряса","Butcher's Apron":"Фартук мясника",
"Hood":"Капюшон","Leather Cap":"Кожаная шапка","Straw Hat":"Соломенная шляпа","Feathered Hat":"Шляпа с пером","Aketon Cap":"Стёганый подшлемник",
"Full Aketon Cap":"Полный стёганый подшлемник","Mail Coif":"Кольчужный капюшон","Nasal Helmet":"Шлем с наносником","Nasal Helmet with Mail":"Шлем с наносником и бармицей",
"Kettle Hat":"Капеллина","Padded Kettle Hat":"Капеллина с подбивкой","Flat Top Helmet":"Плосковерхий шлем","Bascinet":"Бацинет","Barbute Helmet":"Барбют",
"Closed Flat Top Helmet":"Закрытый плосковерхий шлем","Full Helm":"Топфхельм","Great Helm":"Топфхельм","Sallet":"Салад","Headscarf":"Платок",
})
# Расходники и трофеи
add({
"Bandage":"Бинт","Antidote":"Противоядие","Fire Pot":"Огненный горшок","Flash Pot":"Слепящий горшок","Smoke Pot":"Дымовой горшок",
"Acid Flask":"Колба с кислотой","Holy Water":"Святая вода","Blessed Water":"Освящённая вода","Snake Oil":"Змеиное масло","Potion of Oblivion":"Зелье забвения",
"Mysterious Jug":"Таинственный кувшин","Unhold Hide":"Шкура унхольда","Unhold's Heart":"Сердце унхольда","Nachzehrer Brain":"Мозг нахцерера",
"Nachzehrer Horn":"Рог нахцерера","Lindwurm Blood":"Кровь линдворма","Lindwurm Scales":"Чешуя линдворма","Lindwurm Bones":"Кости линдворма",
"Witch Hair":"Волосы ведьмы","Poison Gland":"Ядовитая железа","Adrenaline Gland":"Железа адреналина","Third Eye":"Третий глаз",
"Glistening Scales":"Блестящая чешуя","Ancient Wood":"Древняя древесина","Heart of the Forest":"Сердце леса","Glowing Resin":"Светящаяся смола",
"Petrified Scream":"Окаменевший крик","Shimmering Ashes":"Мерцающий пепел","Mysterious Herbs":"Таинственные травы","Sulfurous Rocks":"Серные камни",
"Thick White Fur":"Густой белый мех","Parched Skin":"Иссохшая кожа","Jagged Fangs":"Зазубренные клыки","Severed Tentacle":"Отрубленное щупальце",
"Serpent Skin":"Змеиная кожа","Acidic Saliva":"Кислотная слюна","Gossamer":"Паутинный шёлк","Poisoned Apple":"Отравленное яблоко",
"Unusually Large Wolf Pelt":"Необычно большая волчья шкура","Raging Hyena Fur":"Мех бешеной гиены","Kraken Plate":"Пластина кракена",
"Giant Skull and Bones":"Череп и кости великана","Wardog Armor":"Доспех боевого пса","Heavy Wardog Armor":"Тяжёлый доспех боевого пса",
"Trade Goods":"Товары","Trophies":"Трофеи","Treasures":"Сокровища","Named Items":"Именные предметы",
})
# Навыки оружия
add({
"Aimed Shot":"Прицельный выстрел","Quick Shot":"Быстрый выстрел","Shoot Bolt":"Выстрел болтом","Shoot Heavy Bolt":"Выстрел тяжёлым болтом",
"Reload":"Перезарядка","Fire Handgonne":"Выстрел из ручницы","Reload Handgonne":"Зарядить ручницу","Sling Stone":"Метнуть камень",
"Chop":"Рубка","Split Man":"Рассечь","Split Shield":"Расколоть щит","Round Swing":"Круговой взмах","Overhead Strike":"Удар сверху",
"Riposte":"Рипост","Spearwall":"Стена копий","Shieldwall":"Стена щитов","Shield Wall":"Стена щитов","Knock Back":"Оттолкнуть",
"Knock Out":"Оглушить","Knock Over":"Сбить с ног","Thrust":"Укол","Stab":"Удар кинжалом","Puncture":"Пронзить","Slash":"Рубящий удар",
"Lunge":"Выпад","Gash":"Рассечение","Decapitate":"Обезглавить","Swing":"Взмах","Strike Down":"Сразить","Cleave":"Рассечь",
"Impale":"Насадить","Repel":"Отбросить","Hook":"Зацепить","Reap":"Пожать","Bash":"Удар","Batter":"Сокрушить","Pound":"Долбить",
"Flail":"Цеп","Lash":"Хлестать","Hail":"Град ударов","Thresh":"Молотить","Shatter":"Раздробить","Demolish Armor":"Разбить броню",
"Destroy Armor":"Разрушить броню","Smite":"Покарать","Strike":"Удар","Prong":"Наколоть","Skewer":"Пронзить","Disarm":"Обезоружить",
"Throw Net":"Бросить сеть","Throw Javelin":"Метнуть дротик","Throw Axe":"Метнуть топор","Throw Spear":"Метнуть копьё",
"Throw Bola":"Метнуть болас","Throw Fire Pot":"Бросить огненный горшок","Throw Flash Pot":"Бросить слепящий горшок",
"Throw Smoke Pot":"Бросить дымовой горшок","Throw Acid Flask":"Бросить колбу с кислотой","Throw Blessed Water":"Бросить освящённую воду",
"Deathblow":"Смертельный удар","Rupture":"Разрыв","Whip":"Кнут","Cascade":"Каскад","Crumble":"Сокрушение","Execute":"Казнить",
"Perforate":"Продырявить","Assault":"Натиск","Indomitable":"Несгибаемый","Footwork":"Работа ног","Rotation":"Смена позиций",
"Recover":"Отдышаться","Adrenaline":"Адреналин","Rally the Troops":"Сплотить войска","Taunt":"Провокация",
})
# Ситуации в поселениях, происхождения отряда
add({
"Abducted Children":"Похищенные дети","Ambushed Trade Routes":"Засады на торговых путях","Archery Contest":"Состязание лучников",
"Besieged":"В осаде","Bread and Games":"Хлеба и зрелищ","Collectors":"Сборщики","Conquered":"Захвачен","Cultist Procession":"Шествие культистов",
"Disappearing Villagers":"Пропадают жители","Disbanded Troops":"Распущенные войска","Drought":"Засуха","Full Nets":"Полные сети",
"Good Harvest":"Хороший урожай","High Spirits":"Приподнятое настроение","Hunting Season":"Сезон охоты","Local Holiday":"Местный праздник",
"Lost at Sea":"Пропали в море","Marauding Greenskins":"Зеленокожие мародёры","Mine Cave In":"Обвал в шахте","Mustering Troops":"Сбор войск",
"Preparing Feast":"Готовится пир","Public Executions":"Публичные казни","Raided":"Разграблен","Razed":"Разрушен","Rebuilding Effort":"Восстановление",
"Refugees":"Беженцы","Rich Veins":"Богатые жилы","Safe Roads":"Безопасные дороги","Sand Storm":"Песчаная буря","Seasonal Fair":"Сезонная ярмарка",
"Short on Food":"Нехватка еды","Sickness":"Болезнь","Slave Revolt":"Восстание рабов","Snow Storms":"Снежные бури","Terrified Villagers":"Напуганные жители",
"Terrifying Nightmares":"Жуткие кошмары","Tournament":"Турнир","Unhold Attacks":"Нападения унхольдов","Warehouse Burned Down":"Сгорел склад",
"Well Supplied":"Хорошее снабжение","Witch Burnings":"Сожжение ведьм",
"A New Company":"Новый отряд","Band of Poachers":"Шайка браконьеров","Beast Slayers":"Истребители чудовищ","Davkul Cultists":"Культисты Давкула",
"Deserters":"Дезертиры","Gladiators":"Гладиаторы","Lone Wolf":"Одинокий волк","Manhunters":"Ловцы людей","Northern Raiders":"Северные налётчики",
"Oathtakers":"Присягнувшие","Peasant Militia":"Крестьянское ополчение","Southern Mercenaries":"Южные наёмники","Trading Caravan":"Торговый караван",
"Anatomists":"Анатомы",
})
# Короткие сообщения и подписи
add({
"discovered!":"обнаружен!","Worth":"Стоимость","Veteran":"Ветеран","Day":"День","Morning":"Утро","Midday":"Полдень","Afternoon":"После полудня",
"Evening":"Вечер","Dusk":"Сумерки","Night":"Ночь","Midnight":"Полночь","Dawn":"Рассвет","Sunrise":"Рассвет","Sunset":"Закат",
"Not interested.":"Не интересует.","Not interested":"Не интересует",
})
# Одиночные слова, которые надо менять и внутри фраз (однозначные имена существ и предметов)
inline = {w: T[w] for w in ["Wiederganger","Nachzehrer","Necrosavant","Unhold","Lindwurm","Webknecht","Schrat","Alp","Hexe","Ghoul",
    "Direwolf","Irrlicht","Kraken","Brigand","Brigands","Greenskins","Orc","Orcs","Goblin","Goblins","Zweihander","Handgonne","Rachegeist","Geist",
    "Gambeson","Falchion","Spetum","Billhook","Khopesh","Bascinet","Sallet","Davkul"] if w in T}
for gi in (1,5,8,9):
    for k,v in GROUPS[gi].items():
        if len(k.split())>=2 and not any(ch in k for ch in "!?") : inline[k]=v
for k in ["Not interested","Not interested.","Try out","Take All","Wait Turn","Level Up","End Turn","Leave Town","Enter Town","Repair All","Sort Items","Repair Items","Hire Mercenary","Set Camp","Break Camp","Lone Wolf","Battle Report","Turn Order","Start Battle","Chance to hit","Chance to hit the head","The Battle","Place item in bag","Place item in stash","Daily Wage","Auto Retreat","Veteran Level","Head Hunter","Bags and Belts","Nine Lives","Quick Hands","Head Armor","Body Armor"]:
    inline.pop(k,None)
inline["Davkul"]="Давкул"
for w in ["Longaxe","Polehammer","Polemace","Warfork","Warbrand","Greatsword","Greataxe","Scimitar","Shamshir","Warhammer","Pitchfork","Handgonne","Crossbow","Arbalester"]:
    if w in T: inline[w]=T[w]
T["Polemace"]="Древковая булава"; inline["Polemace"]=T["Polemace"]
T["Warfork"]="Боевые вилы"; inline["Warfork"]=T["Warfork"]
inline["Handgonnes"]="ручницы"; inline["Hounds"]="псы"
inline.update({"Unholds":"унхольды","Wiedergangers":"видергангеры","Nachzehrers":"нахцереры","Webknechts":"веберкнехты",
  "Lindwurms":"линдворма","Alps":"альпы","Schrats":"шраты","Ghouls":"гули","Direwolves":"лютоволки","Necrosavants":"некросаванты",
  "Hexen":"ведьмы","Geists":"призраки"})
skills_cs = {"Knock Out":"«Оглушить»","Knock Over":"«Сбить с ног»","Knock Back":"«Оттолкнуть»","Strike Down":"«Сразить»",
 "Split Shield":"«Расколоть щит»","Round Swing":"«Круговой взмах»","Shieldwall":"«Стена щитов»","Spearwall":"«Стена копий»",
 "Riposte":"«Рипост»","Lash":"«Хлестать»","Hail":"«Град ударов»","Pound":"«Долбить»","Thresh":"«Молотить»","Shatter":"«Раздробить»",
 "Destroy Armor":"«Разрушить броню»","Demolish Armor":"«Разбить броню»","Gash":"«Рассечение»","Split Man":"«Рассечь»",
 "Deathblow":"«Смертельный удар»","Puncture":"«Пронзить»","Overhead Strike":"«Удар сверху»","Aimed Shot":"«Прицельный выстрел»",
 "Quick Shot":"«Быстрый выстрел»","Rally the Troops":"«Сплотить войска»","Indomitable":"«Несгибаемый»","Footwork":"«Работа ног»",
 "Rotation":"«Смена позиций»","Recover":"«Отдышаться»","Adrenaline":"«Адреналин»","Taunt":"«Провокация»","Decapitate":"«Обезглавить»",
 "Reap":"«Пожать»","Impale":"«Насадить»","Repel":"«Отбросить»","Disarm":"«Обезоружить»","Cudgel":"«Дубасить»","Batter":"«Сокрушить»",
 "Smite":"«Покарать»","Lunge":"«Выпад»","Thrust":"«Укол»","Swing":"«Взмах»","Stab":"«Удар кинжалом»","Chop":"«Рубка»","Cleave":"«Рассечь»",
 "Bash":"«Удар»","Slash":"«Рубящий удар»","Execute":"«Казнить»","Perforate":"«Продырявить»","Rupture":"«Разрыв»","Hook":"«Зацепить»"}
rewrite = {"Melee and Ranged Defense":"defense in close combat and against ranged attacks",
 "Melee and Ranged Skill":"melee and ranged combat skill","Melee Defense":"defense in close combat","Melee Defence":"defense in close combat",
 "Ranged Defense":"defense against ranged attacks","Ranged Defence":"defense against ranged attacks",
 "Melee Skill":"melee skill","Ranged Skill":"ranged combat skill","Hitpoints":"health","Hit Points":"health","hitpoints":"health",
 "Battle Brothers":"Battle Brothers"}
rewrite.pop("Battle Brothers"); inline["Gilder"]="Позолотитель"; inline["Ijirok"]="Иджирок"
# Подсказки только для ИИ-переводчика: слова, которые он путает («packhorse» → «верблюд»).
llm_hints = {
 "packhorse": "вьючная лошадь", "sellsword": "наёмник", "sellswords": "наёмники", "mercenary company": "отряд наёмников",
 "crowns": "кроны", "brothers": "братья", "the company": "отряд", "warband": "отряд", "renown": "известность",
 "militia": "ополчение", "noble house": "благородный дом",
 "tiles": "клетки", "action points": "очки действия", "hitpoints": "очки здоровья",
}

fixes = {
"Защита мели":"Защита в ближнем бою","Защита Melee":"Защита в ближнем бою","дальнобойная оборона":"защита от дальних атак",
"Боевые братья":"Боевые братья","Баттл-Братья":"Боевые братья","Бэттл Бразерс":"Боевые братья",
"коронок":"крон","Обнаружено!":"обнаружен!","обнаружено!":"обнаружен!","Обнаружен!":"обнаружен!","лучшие руки":"лучшее оружие","лучших рук":"лучшего оружия","совершенно чувственный":"вполне в своём уме",
"Получите нам":"Добудь нам","Реквизиционные поставки":"Реквизировать припасы","на завершение":"по завершении",
"плиток":"клеток","плитки":"клетки","плитку":"клетку","плитка":"клетка","плиткой":"клеткой","плитках":"клетках","плиткам":"клеткам",
"оборота":"хода","оборотов":"ходов","оборот":"ход","следующего поворота":"следующего хода","текущего поворота":"текущего хода","еще один поворот":"ещё один ход","каждый поворот":"каждый ход",
"точек действий":"очков действия","точек действия":"очков действия","точки действия":"очка действия","точку действия":"очко действия",
"точке действия":"очке действия","точка действия":"очко действия","точкам действия":"очкам действия",
"точку перка":"очко перка","точки перка":"очка перка","точек перка":"очков перка",
"при посадке хита":"при попадании","Хит-пойнты":"Здоровье","хит-пойнты":"здоровье","хитпоинтов":"здоровья","Хитпоинты":"Здоровье",
"Resolve":"решимость","перегруженный":"подавленный","кливерами":"тесаками","кливеры":"тесаки",
}
T.pop("discovered!")
json.dump({"inline_phrases":False,"id":"battle_brothers","name":"Battle Brothers","description":"Термины игры Battle Brothers: характеристики, перки, черты, ранения, враги, оружие и броня, свита, события.",
  "terms":T,"inline":inline,"fixes":{k:v for k,v in fixes.items() if k!=v},"inline_cs":skills_cs,"rewrite":rewrite,"proper":["Davkul","Ijirok","Gilder"],"hints":llm_hints},open(__import__('pathlib').Path(__file__).resolve().parents[2] / 'screen_translator' / 'glossaries' / 'battle_brothers.json','w',encoding='utf-8'),ensure_ascii=False,indent=1)
print(len(T), len(inline))
