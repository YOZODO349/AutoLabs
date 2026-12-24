#!/system/bin/sh
# 手机上引擎的开关（以 shell 身份运行；手机 App 经 Shizuku 调用，电脑上也可以 adb shell 调）。
#   sh gp.sh start    后台启动（面板 + 定时 + 运行），已经在跑就什么都不做；引擎进程意外退出会自己重启
#   sh gp.sh stop     停掉（不再自动重启）
#   sh gp.sh status   在不在跑
G=/data/local/tmp/gamepilot
R=$G/usr
LOG=$G/app/runs/mobile.log
running() { pgrep -f "gamepilot[.]mobile" >/dev/null; }
case "${1:-status}" in
  start)
    rm -f $G/stop
    if pgrep -f "gp.sh loop" >/dev/null; then echo "running"; exit 0; fi
    setsid sh $G/gp.sh loop </dev/null >/dev/null 2>&1 &
    echo "started" ;;
  loop)
    mkdir -p $G/tmp $G/app/runs
    cd $G/app || exit 1
    while [ ! -f $G/stop ]; do
      LD_LIBRARY_PATH=$R/lib PYTHONHOME=$R HOME=$G TMPDIR=$G/tmp PYTHONPATH=$G/app/src PYTHONUNBUFFERED=1 \
        $R/bin/python3 -W ignore -m gamepilot.mobile </dev/null >>$LOG 2>&1
      code=$?
      [ -f $G/stop ] && break
      echo "$(date '+%Y-%m-%d %H:%M:%S') [手机] 引擎退出（代码 $code），5 秒后重启" >>$LOG
      pkill -f com.genymobile.scrcpy.Server >/dev/null 2>&1
      sleep 5
    done ;;
  stop)
    touch $G/stop || exit 1
    pkill -f "gp.sh loop" >/dev/null 2>&1
    pkill -f "gamepilot[.]mobile" >/dev/null 2>&1
    # 空闲时没有画面服务，pkill 的返回值不能代表引擎是否停止。
    pkill -f com.genymobile.scrcpy.Server >/dev/null 2>&1 || true
    tries=0
    while running || pgrep -f "gp[.]sh loop" >/dev/null; do
      [ "$tries" -lt 40 ] || exit 1
      tries=$((tries + 1))
      sleep 0.1
    done
    echo stopped ;;
  status)
    if running; then echo "running"; else echo "stopped"; fi ;;
esac
