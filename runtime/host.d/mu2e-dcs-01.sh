# shellcheck shell=sh
# host.d/mu2e-dcs-01.sh (stream A1; DESIGN A.2 and B.5): sourced by sh.d/80-host on mu2e-dcs-01
# only. CRV power-over-ethernet control and ROC consoles, reachable only from the DCS host; copied
# from the live ~mu2eshift/.aliases (crv-cmd was added there by hand).
alias crv-poe='python3 ~/CRVFirmware/scripts/poe_ctl.py'
alias crv-cmd='python3 ~/CRVFirmware/scripts/rocCmd.py'
alias crv-roc1='telnet 192.168.157.91 5003'
alias crv-roc2='telnet 192.168.157.92 5003'
