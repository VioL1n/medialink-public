#!/bin/sh
cd "$(dirname "$0")" || exit 1
sh ./start.sh
result=$?
printf '\n按回车键关闭窗口…'
read -r answer
exit "$result"
