' FaceID'yi pencere acmadan baslatir ve tarayicida arayuzu acar (ac.ps1). FaceID kisayolu bunu calistirir.
Set kabuk = CreateObject("WScript.Shell")
klasor = CreateObject("Scripting.FileSystemObject").GetParentFolderName(WScript.ScriptFullName)
kabuk.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & klasor & "\ac.ps1""", 0, False
