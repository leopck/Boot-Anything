# Builds one app into $(BUILD)/$(APP).efi. apps/build.sh sets the variables:
#   APP         the app's name
#   SOURCES     its C files
#   APP_CFLAGS  extra compiler options for its files
#   CROSS       the prefix of the compiler for x86-64, such as x86_64-elf-
#   BUILD       the folder for everything built

PLATFORM := platform
PLATFORM_SOURCES := $(wildcard $(PLATFORM)/*.c $(PLATFORM)/libc/*.c)
OBJECTS := $(patsubst %.c,$(BUILD)/$(APP)/%.o,$(SOURCES)) $(patsubst %.c,$(BUILD)/platform/%.o,$(PLATFORM_SOURCES))

# UEFI programs share the firmware's stack with its interrupt handlers, hence no red zone. The
# rest makes code that runs at any address, without a C library.
CFLAGS := -std=gnu11 -O2 -g0 -ffreestanding -fpie -fvisibility=hidden -mno-red-zone \
	-fno-stack-protector -fno-stack-check -fno-asynchronous-unwind-tables -fno-unwind-tables \
	-ffunction-sections -fdata-sections -Wall -Wextra -Wno-unused-parameter \
	-I$(PLATFORM) -I$(PLATFORM)/libc/include
LDFLAGS := -pie --no-dynamic-linker -static -z noexecstack --gc-sections -T $(PLATFORM)/app.ld

$(BUILD)/$(APP).efi: $(BUILD)/$(APP).elf $(PLATFORM)/elf2efi.py
	python3 $(PLATFORM)/elf2efi.py $< $@.new
	mv $@.new $@

$(BUILD)/$(APP).elf: $(OBJECTS) $(PLATFORM)/app.ld
	$(CROSS)ld $(LDFLAGS) -o $@ $(OBJECTS)

$(BUILD)/$(APP)/%.o: %.c
	@mkdir -p $(dir $@)
	$(CROSS)gcc $(CFLAGS) $(APP_CFLAGS) -MMD -MP -c $< -o $@

$(BUILD)/platform/%.o: %.c
	@mkdir -p $(dir $@)
	$(CROSS)gcc $(CFLAGS) -MMD -MP -c $< -o $@

-include $(OBJECTS:.o=.d)
