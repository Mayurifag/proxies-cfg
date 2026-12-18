.DEFAULT_GOAL := ci
commands := ci teardown test status logs flush-dns update-geodata add-domain add-geosite remove-domain doctor
.PHONY: $(commands) setup normal travel-tcp travel-udp restart generate-config unlock lock install-hooks linux-firewall

export PROXIES_CFG_DOMAIN := $(value domain)
export PROXIES_CFG_GEOSITE := $(value geosite)
export PROXIES_CFG_PROXY := $(value proxy)
unexport domain geosite proxy

ifeq ($(OS),Windows_NT)
  run = pwsh.exe -ExecutionPolicy Bypass -File windows/$(1).ps1
else
  platform := $(if $(filter Darwin,$(shell uname)),macos,linux)
  run = bash $(platform)/$(1).sh
endif

test: ci
$(commands):
	$(call run,$(subst -,_,$@))

generate-config:
	@$(call run,generate_config)

setup normal: export PROXIES_CFG_MODE := normal
travel-tcp travel-udp: export PROXIES_CFG_MODE = $@
restart normal travel-tcp travel-udp:
	$(call run,setup) -Restart

setup:
	$(call run,setup)

linux-firewall:
	bash linux/ufw.sh install

unlock:
	git-crypt unlock

lock:
	git-crypt lock

install-hooks:
	git config core.hooksPath .githooks
	@echo 'pre-commit hook active.'
