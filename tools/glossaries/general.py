"""Исходник словаря: python tools/glossaries/general.py — пересобирает JSON в screen_translator/glossaries/."""
import json
terms = {
# Меню и кнопки
"New Game":"Новая игра","Load Game":"Загрузить игру","Save Game":"Сохранить игру","Continue":"Продолжить",
"Resume":"Продолжить","Options":"Настройки","Settings":"Настройки","Quit":"Выход","Quit Game":"Выйти из игры",
"Exit":"Выход","Exit Game":"Выйти из игры","Back":"Назад","Cancel":"Отмена","OK":"ОК","Ok":"ОК","Okay":"Хорошо",
"Accept":"Принять","Decline":"Отказаться","Confirm":"Подтвердить","Apply":"Применить","Close":"Закрыть",
"Yes":"Да","No":"Нет","Done":"Готово","Next":"Далее","Previous":"Назад","Skip":"Пропустить","Retry":"Повторить",
"Restart":"Начать заново","Main Menu":"Главное меню","Credits":"Авторы","Loading":"Загрузка","Loading...":"Загрузка…",
"Saving...":"Сохранение…","Paused":"Пауза","Pause":"Пауза","Start":"Начать","Play":"Играть","Help":"Справка",
"Tutorial":"Обучение","Difficulty":"Сложность","Easy":"Легко","Normal":"Нормально","Hard":"Сложно",
"Veteran":"Ветеран","Expert":"Эксперт","Beginner":"Новичок","Graphics":"Графика","Audio":"Звук","Sound":"Звук",
"Music":"Музыка","Controls":"Управление","Gameplay":"Игровой процесс","Video":"Видео","Language":"Язык",
"Resolution":"Разрешение","Fullscreen":"Полный экран","Windowed":"В окне","Borderless":"Без рамки",
"Master Volume":"Общая громкость","Music Volume":"Громкость музыки","Sound Volume":"Громкость звука",
"Brightness":"Яркость","Keybindings":"Клавиши","Default":"По умолчанию","Reset":"Сбросить","Save":"Сохранить",
"Load":"Загрузить","Delete":"Удалить","Rename":"Переименовать","Quicksave":"Быстрое сохранение",
"Quickload":"Быстрая загрузка","Autosave":"Автосохранение","Achievements":"Достижения","Statistics":"Статистика",
"Leave":"Уйти","Enter":"Войти","Travel":"Отправиться","Wait":"Ждать","Rest":"Отдохнуть","End Turn":"Завершить ход",
"Retreat":"Отступить","Flee":"Бежать","Attack":"Атака","Defend":"Защищаться","Inventory":"Инвентарь",
"Equipment":"Снаряжение","Equip":"Надеть","Unequip":"Снять","Use":"Использовать","Drop":"Выбросить",
"Buy":"Купить","Sell":"Продать","Repair":"Починить","Hire":"Нанять","Dismiss":"Уволить","Trade":"Торговать",
"Market":"Рынок","Shop":"Магазин","Price":"Цена","Value":"Стоимость","Worth":"Стоимость","Weight":"Вес",
"Gold":"Золото","Level":"Уровень","Level Up":"Новый уровень","Experience":"Опыт","Health":"Здоровье",
"Damage":"Урон","Armor":"Броня","Armour":"Броня","Defense":"Защита","Defence":"Защита","Speed":"Скорость",
"Strength":"Сила","Stamina":"Выносливость","Skills":"Навыки","Abilities":"Способности","Character":"Персонаж",
"Characters":"Персонажи","Party":"Отряд","Map":"Карта","World Map":"Карта мира","Quest":"Задание",
"Quests":"Задания","Journal":"Журнал","Objectives":"Цели","Objective":"Цель","Reward":"Награда",
"Rewards":"Награды","Payment":"Оплата","Victory":"Победа","Defeat":"Поражение","Game Over":"Конец игры",
"You Died":"Вы погибли","Tooltip":"Подсказка","Info":"Сведения","Details":"Подробнее","Description":"Описание",
"Day":"День","Night":"Ночь","Morning":"Утро","Afternoon":"День","Evening":"Вечер","Midday":"Полдень",
"Midnight":"Полночь","Dawn":"Рассвет","Dusk":"Сумерки","Sunrise":"Восход","Sunset":"Закат",
"Not interested":"Не интересует","Not interested.":"Не интересует.","Press any key":"Нажмите любую клавишу",
"Press any key to continue":"Нажмите любую клавишу, чтобы продолжить","Click to continue":"Щёлкните, чтобы продолжить",
"Are you sure?":"Вы уверены?","Total":"Всего","None":"Нет","All":"Все","Filter":"Фильтр","Sort":"Сортировка",
"Search":"Поиск","Version":"Версия","Locked":"Закрыто","Unlocked":"Открыто","Empty":"Пусто","Free":"Бесплатно",
}
fixes = {
"Сташ":"Тайник",
}
json.dump({"inline_phrases":False,"id":"general","name":"Общий (интерфейс игр)","description":"Кнопки и подписи, которые встречаются почти во всех играх: меню, настройки, время суток.","terms":terms,"inline":{},"fixes":fixes},open(__import__('pathlib').Path(__file__).resolve().parents[2] / 'screen_translator' / 'glossaries' / 'general.json','w',encoding='utf-8'),ensure_ascii=False,indent=1)
print(len(terms))
