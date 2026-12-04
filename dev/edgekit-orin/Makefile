SHELL := /bin/bash
ROOT_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
.RECIPEPREFIX := >

include $(ROOT_DIR)/config.mk

export PROJECT_NAME SSH_ALIAS JETSON_HOST JETSON_USER REMOTE_WORKSPACE

.PHONY: help inventory login audit push sync pull-data push-data pull-models push-models

help:
>@echo "可用目标:"
>@echo "  make inventory   查看本地仓库与 Jetson 远端工作区信息"
>@echo "  make login       登录 Jetson Orin"
>@echo "  make audit       查看本地分支与远端工作区概况"
>@echo "  make push        把当前 lerobot 仓库代码同步到远端 (不含数据和模型)"
>@echo "  make sync        把远端工作区代码快照合并回本地仓库 (不含数据和模型)"
>@echo "  make pull-data   将远端设备采集的 data 目录拉取到本地"
>@echo "  make push-data   将本地的 data 目录推送到远端设备"
>@echo "  make pull-models 将远端的 outputs 目录(模型)拉取到本地"
>@echo "  make push-models 将本地的 outputs 目录(模型)推送到远端设备"

inventory:
>@cd "$(ROOT_DIR)" && ./tools/inventory.sh

login:
>@cd "$(ROOT_DIR)" && ./tools/login.sh

audit:
>@cd "$(ROOT_DIR)" && ./tools/audit.sh

push:
>@cd "$(ROOT_DIR)" && ./tools/push.sh

sync:
>@cd "$(ROOT_DIR)" && ./tools/sync.sh

pull-data:
>@cd "$(ROOT_DIR)" && ./tools/pull_data.sh

push-data:
>@cd "$(ROOT_DIR)" && ./tools/push_data.sh

pull-models:
>@cd "$(ROOT_DIR)" && ./tools/pull_models.sh

push-models:
>@cd "$(ROOT_DIR)" && ./tools/push_models.sh
