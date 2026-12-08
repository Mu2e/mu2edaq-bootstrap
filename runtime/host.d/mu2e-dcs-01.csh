# host.d/mu2e-dcs-01.csh (sourced by 80-host on mu2e-dcs-01 only). DESIGN A.2 and B.5.
# CRV power-over-ethernet control and the ROC consoles, which are reachable from the DCS host
# only; copied from the live ~mu2eshift/.aliases. The csh twin of host.d/mu2e-dcs-01.sh.
alias crv-poe 'python3 ~/CRVFirmware/scripts/poe_ctl.py'
alias crv-cmd 'python3 ~/CRVFirmware/scripts/rocCmd.py'
alias crv-roc1 'telnet 192.168.157.91 5003'
alias crv-roc2 'telnet 192.168.157.92 5003'
