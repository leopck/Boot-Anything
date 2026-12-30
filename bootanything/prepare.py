"""Prepare network disks with Microsoft's setup system, which starts from the network as well.

Windows can only start from a network disk if it knows the network adapter before it has any disk.
So a computer of the right kind does this work itself: its own adapter is there to copy.
"""

from __future__ import annotations

import re
import struct
import xml.etree.ElementTree as ElementTree
from pathlib import Path

from .images import Task

WIM_HEADER_BYTES = 208
WIM_XML_ENTRY = 72
"""Where the header of a WIM file says which part of the file describes the editions."""


def read_editions(sources: Path) -> list[dict]:
    """The editions of Windows inside Microsoft's setup files, with the number each one has."""
    path = find_install_file(sources)
    if path is None:
        return []
    with path.open("rb") as file:
        header = file.read(WIM_HEADER_BYTES)
        if header[:5] != b"MSWIM":
            return []
        packed_size, offset = struct.unpack("<QQ", header[WIM_XML_ENTRY:WIM_XML_ENTRY + 16])
        file.seek(offset)
        text = file.read(packed_size & (1 << 56) - 1).decode("utf-16")
    return [
        {"number": int(image.get("INDEX", 0)), "name": image.findtext("DISPLAYNAME") or image.findtext("NAME") or ""}
        for image in ElementTree.fromstring(text).iter("IMAGE")
    ]


def find_install_file(sources: Path) -> Path | None:
    return next((path for name in ("install.wim", "install.esd") if (path := sources / name).is_file()), None)


# The script finds its disks by the name that scsi.py gives them, so it can never touch another one.
# diskpart has no other way to tell, and a wrong guess would erase the computer's own disk.
SCRIPT = r"""
net use R: \\@{address}\reports %account% >nul 2>&1 || goto no_reports
set token=@{token}
set windows=
set games=
set adapters=
set missing=0
set net=HKLM\SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}
set early=HKLM\BootAnything\DriverDatabase
set late=HKLM\BootAnythingDrivers\DriverDatabase
call :step Looking for the network disks
for /l %%N in (0,1,31) do call :look %%N
@{tasks}
call :step done
echo.
echo   Finished. This computer restarts now.
ping -n 6 127.0.0.1 >nul
wpeutil reboot
exit

:no_reports
rem Without its reports Boot-Anything never learns that the work is done, and would start it again and again.
echo.
net use R: \\@{address}\reports %account%
echo   This computer cannot write to Boot-Anything's reports folder, so it changed nothing.
echo   Type "exit" to restart this computer.
cmd /k
wpeutil reboot
exit

:step
echo.
echo   %*
>R:\%token%.txt echo %*
exit /b 0

:stop
call :step failed: %*
if exist X:\Windows\Logs\DISM\dism.log copy /y X:\Windows\Logs\DISM\dism.log R:\%token%.log >nul
echo.
echo   Type "exit" to restart this computer.
cmd /k
wpeutil reboot
exit

:diskpart
diskpart /s X:\diskpart.txt >X:\diskpart.log 2>&1 && exit /b 0
type X:\diskpart.log
exit /b 1

:look
if %missing% geq 3 exit /b 0
(echo select disk %1& echo detail disk) >X:\diskpart.txt
diskpart /s X:\diskpart.txt >X:\diskpart.log 2>&1 || (set /a missing+=1& exit /b 0)
find "Boot-Any Windows" X:\diskpart.log >nul && set windows=%1
find "Boot-Any Games" X:\diskpart.log >nul && set games=%1
exit /b 0

:format_games
if not defined games call :stop The game disk did not appear on this computer
call :step Preparing the game disk
(
  echo select disk %games%
  echo online disk noerr
  echo attributes disk clear readonly noerr
  echo clean
  echo convert gpt
  echo create partition primary
  echo format quick fs=ntfs label=Games
) >X:\diskpart.txt
call :diskpart || call :stop The game disk could not be formatted
exit /b 0

:install_windows
if not defined windows call :stop The Windows disk did not appear on this computer
call :step Preparing the Windows disk
(
  echo select disk %windows%
  echo online disk noerr
  echo attributes disk clear readonly noerr
  echo clean
  echo convert gpt
  echo create partition efi size=300
  echo format quick fs=fat32 label=System
  echo assign letter=S
  echo create partition msr size=16
  echo create partition primary
  echo format quick fs=ntfs label=Windows
  echo assign letter=W
) >X:\diskpart.txt
call :diskpart || call :stop The Windows disk could not be formatted
call :step Copying Windows. This takes several minutes
dism /Apply-Image /ImageFile:Z:\sources\@{install_file} /Index:@{edition} /ApplyDir:W:\ || call :stop Windows could not be copied
bcdboot W:\Windows /s S: /f UEFI || call :stop The boot files could not be written
rem Repairing itself would only make matters worse on a disk that many computers share.
bcdedit /store S:\EFI\Microsoft\Boot\BCD /set {default} recoveryenabled no
call :step Setting up Windows for a network disk
mkdir W:\Windows\BootAnything W:\Windows\Panther 2>nul
copy /y %SYSTEMROOT%\System32\network-disks.xml W:\Windows\BootAnything\ >nul || call :stop Windows could not be set up for the game disk
copy /y %SYSTEMROOT%\System32\first-start.xml W:\Windows\Panther\unattend.xml >nul || call :stop Windows could not be set up for the game disk
reg load HKLM\BootAnything W:\Windows\System32\config\SYSTEM || call :stop The settings of Windows could not be opened
for /f %%S in ('reg query HKLM\BootAnything ^| find "ControlSet0"') do call :settings %%S
reg unload HKLM\BootAnything
goto adapt

:settings
rem 4: leave the computer's own disks alone, so that a shared Windows cannot change them. Windows then
rem keeps the game disk off as well, until the task in network-disks.xml turns it on.
reg add %1\Services\partmgr\Parameters /v SanPolicy /t REG_DWORD /d 4 /f >nul || call :stop The settings of Windows could not be changed
rem Wait longer for the disk than for one inside the computer.
reg add %1\Services\disk /v TimeOutValue /t REG_DWORD /d 120 /f >nul || call :stop The settings of Windows could not be changed
rem Hibernation would keep a state that no longer fits the disk at the next start.
reg add "%1\Control\Session Manager\Power" /v HiberbootEnabled /t REG_DWORD /d 0 /f >nul || call :stop The settings of Windows could not be changed
reg add %1\Control\Power /v HibernateEnabled /t REG_DWORD /d 0 /f >nul || call :stop The settings of Windows could not be changed
reg add %1\Control\BitLocker /v PreventDeviceEncryption /t REG_DWORD /d 1 /f >nul || call :stop The settings of Windows could not be changed
exit /b 0

:adapt_windows
if not defined windows call :stop The Windows disk did not appear on this computer
(
  echo select disk %windows%
  echo online disk noerr
  echo select partition 3
  echo assign letter=W
) >X:\diskpart.txt
call :diskpart || call :stop Windows was not found on its disk
goto adapt

:adapt
call :step Adding the network adapter of this computer
rem Windows keeps its drivers in two lists. It reads the one in SYSTEM before it has any disk, and the
rem one in DRIVERS later. Only drivers of "boot critical" classes get into the early list, and network
rem adapters are not such a class. The three steps below do what Microsoft's own setup does for iSCSI:
rem mark the class, let DISM set up the driver, and copy its registration to the early list.
reg load HKLM\BootAnything W:\Windows\System32\config\SYSTEM || call :stop The settings of Windows could not be opened
for /f %%S in ('reg query HKLM\BootAnything ^| find "ControlSet0"') do call :mark_class %%S
reg unload HKLM\BootAnything
if defined drivers dism /Image:W:\ /Add-Driver /Driver:Y:\ /Recurse
set infs=
set packages=
reg load HKLM\BootAnythingDrivers W:\Windows\System32\config\DRIVERS || call :stop The drivers of Windows could not be opened
for /f "delims=" %%K in ('reg query "%net%" ^| find "}\0"') do call :find_driver "%%K"
reg unload HKLM\BootAnythingDrivers
if not defined packages call :stop Windows has no driver for this network adapter. Put one into data/drivers on the server
for %%P in (%packages%) do for %%I in (W:\Windows\System32\DriverStore\FileRepository\%%P\*.inf) do dism /Image:W:\ /Add-Driver /Driver:%%I
reg load HKLM\BootAnything W:\Windows\System32\config\SYSTEM
reg load HKLM\BootAnythingDrivers W:\Windows\System32\config\DRIVERS
for %%P in (%packages%) do reg copy "%late%\DriverPackages\%%P" "%early%\DriverPackages\%%P" /s /f >nul || call :stop The network driver could not be set up
for %%I in (%infs%) do call :copy_driver %%I
reg unload HKLM\BootAnything
reg unload HKLM\BootAnythingDrivers
for /f "delims=" %%K in ('reg query "%net%" ^| find "}\0"') do call :adapter "%%K"
if not defined adapters call :stop No wired network adapter was found
exit /b 0

:mark_class
rem reg.exe cannot write a value of this type, but it can copy the one that storage adapters have.
set mark=Properties\{6a3433f4-5626-40e8-a9b9-dbd9ecd2884b}\0003
set class=%1\Control\Class
reg copy "%class%\{4d36e97b-e325-11ce-bfc1-08002be10318}\%mark%" "%class%\{4d36e972-e325-11ce-bfc1-08002be10318}\%mark%" /s /f >nul || call :stop The network adapter could not be marked as needed at the start
exit /b 0

:describe
rem Sets guid, and device for a wired adapter that really exists.
set guid=
set device=
set type=
for /f "tokens=2,*" %%A in ('reg query %1 /v NetCfgInstanceId 2^>nul ^| find "REG_SZ"') do set guid=%%B
for /f "tokens=2,*" %%A in ('reg query %1 /v DeviceInstanceID 2^>nul ^| find "REG_SZ"') do set "device=%%B"
for /f "tokens=2,*" %%A in ('reg query %1 /v *IfType 2^>nul ^| find "REG_DWORD"') do set type=%%B
if not "%type%"=="0x6" set device=
if /i "%device:~0,4%"=="ROOT" set device=
if /i "%device:~0,4%"=="SWD\" set device=
exit /b 0

:find_driver
call :describe %1
if not defined device exit /b 0
call :find_ids HardwareID
call :find_ids CompatibleIDs
exit /b 0

:find_ids
set ids=
for /f "tokens=2,*" %%A in ('reg query "HKLM\SYSTEM\CurrentControlSet\Enum\%device%" /v %1 2^>nul ^| find "REG_MULTI_SZ"') do set "ids=%%B"
if not defined ids exit /b 0
set "ids=%ids:\0=" "%"
for %%I in ("%ids%") do call :find_inf %%I
exit /b 0

:find_inf
for /f "tokens=1" %%A in ('reg query "%late%\DeviceIds\%~1" 2^>nul ^| find "REG_BINARY"') do call :remember_inf %%A
exit /b 0

:remember_inf
echo " %infs% " | find /i " %1 " >nul && exit /b 0
set infs=%infs% %1
for /f "tokens=2,*" %%A in ('reg query "%late%\DriverInfFiles\%1" /v Active ^| find "REG_SZ"') do set packages=%packages% %%B
exit /b 0

:copy_driver
echo   Driver %1
reg copy "%late%\DriverInfFiles\%1" "%early%\DriverInfFiles\%1" /s /f >nul || call :stop The network driver could not be set up
for /f "delims=" %%K in ('reg query "%late%\DeviceIds" /s /f %1 /v /e ^| find "HKEY"') do call :copy_key "%%K"
for /f "delims=" %%K in ('reg query "%late%\DriverFiles" /s /f %1 /d /e ^| find "HKEY"') do call :copy_key "%%K"
exit /b 0

:copy_key
set "key=%~1"
set "key=%key:*\DriverDatabase\=%"
reg copy "%late%\%key%" "%early%\%key%" /f >nul || call :stop The network driver could not be set up
exit /b 0

:adapter
call :describe %1
if not defined device exit /b 0
echo   "%device%"
dism /Image:W:\ /Add-NetAdapter /HostAdapter:%guid% /BootDriver:ms_tcpip /BootDriver:ms_tcpip6 || call :stop The network adapter could not be added
set adapters=1
exit /b 0
"""

# Turns on the disks from the network at every start, and only those.
NETWORK_DISKS_TASK = """<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Turns on the game disk that Boot-Anything provides over the network.</Description>
  </RegistrationInfo>
  <Triggers><BootTrigger><Enabled>true</Enabled></BootTrigger></Triggers>
  <Principals>
    <Principal id="System"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal>
  </Principals>
  <Settings>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="System">
    <Exec>
      <Command>powershell.exe</Command>
      <Arguments>-NoProfile -NonInteractive -Command "Get-Disk | Where-Object BusType -eq iSCSI | Where-Object IsBoot -eq $false | ForEach-Object { $_ | Set-Disk -IsOffline $false; $_ | Set-Disk -IsReadOnly $false }"</Arguments>
    </Exec>
  </Actions>
</Task>
"""

# Windows reads this as its answer file when it starts for the first time. Tasks cannot be added
# to a Windows that is not running.
FIRST_START = r"""<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
  <settings pass="specialize">
    <component name="Microsoft-Windows-Deployment" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <RunSynchronous>
        <RunSynchronousCommand wcm:action="add">
          <Order>1</Order>
          <Path>schtasks /create /f /tn "Boot-Anything network disks" /xml C:\Windows\BootAnything\network-disks.xml</Path>
        </RunSynchronousCommand>
      </RunSynchronous>
    </component>
  </settings>
</unattend>
"""

FILES = {"network-disks.xml": NETWORK_DISKS_TASK, "first-start.xml": FIRST_START}
"""Files that SCRIPT copies into Windows, by the name they have in Microsoft's setup system."""

CALLS = {Task.INSTALL: "install_windows", Task.ADAPT: "adapt_windows", Task.FORMAT: "format_games"}


def render_values(tasks: tuple[Task, ...], token: str, edition: int, install_file: str) -> dict[str, str]:
    """What SCRIPT needs to know."""
    if not re.fullmatch(r"[0-9a-f]+", token):
        raise ValueError("unexpected characters in a token")
    return {
        "tasks": "\n".join(f"call :{CALLS[task]}" for task in tasks),
        "token": token, "edition": str(edition), "install_file": install_file,
    }
