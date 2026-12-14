# Подключается во все шаги (BASH_ENV): при ошибке пишет в аннотацию, какая команда упала.
set -E
trap 'echo "::error title=Ошибка в шаге::строка $LINENO: $BASH_COMMAND (код $?)"' ERR
