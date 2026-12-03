import tkinter as tk
from tkinter import scrolledtext, font as tkfont
import pymem
import pymem.process
import re
import os
from datetime import datetime, timedelta
import ctypes
from ctypes import windll
import time
import threading
import win32gui
import win32con

class Offsets:
    def __init__(self):
        self.offsets = {}
        self.parse_offsets()
    
    def parse_offsets(self):
        offsets_path = os.path.join("api", "offsets.hpp")
        if not os.path.exists(offsets_path):
            print(f"ERROR: {offsets_path} not found!")
            print("Please create offsets.hpp file manually")
            return
        
        try:
            with open(offsets_path, "r") as f:
                content = f.read()
                pattern = r"namespace (\w+) \{([^}]+)\}"
                for match in re.finditer(pattern, content):
                    ns = match.group(1)
                    block = match.group(2)
                    offset_pattern = r"inline constexpr uintptr_t (\w+) = (0x[0-9a-fA-F]+);"
                    for off_match in re.finditer(offset_pattern, block):
                        name = off_match.group(1)
                        value = int(off_match.group(2), 16)
                        self.offsets[f"{ns}.{name}"] = value
            print(f"Loaded {len(self.offsets)} offsets from offsets.hpp")
        except Exception as e:
            print(f"Error parsing offsets.hpp: {e}")

class MemFunctions:
    def __init__(self, pm, offsets, parent=None):
        self.pm = pm
        self.offsets = offsets
        self.datamodel = None
        self.players = None
        self.workspace = None
        self.parent = parent
        self.noclip_state = False
    
    def get_datamodel(self):
        if self.datamodel:
            return self.datamodel
        try:
            base = self.pm.base_address
            if not base:
                return None
            
            fake_ptr_offset = self.offsets.get("FakeDataModel.Pointer")
            if not fake_ptr_offset:
                print(f"Missing FakeDataModel.Pointer offset")
                return None
            
            fake_ptr = base + fake_ptr_offset
            fake_dm = self.pm.read_longlong(fake_ptr)
            
            if not fake_dm or fake_dm == 0:
                print(f"FakeDataModel is null at 0x{fake_ptr:X}")
                return None
            
            real_dm_offset = self.offsets.get("FakeDataModel.RealDataModel")
            if not real_dm_offset:
                print(f"Missing FakeDataModel.RealDataModel offset")
                return None
            
            self.datamodel = self.pm.read_longlong(fake_dm + real_dm_offset)
            
            if not self.datamodel or self.datamodel == 0:
                print(f"RealDataModel is null at 0x{fake_dm + real_dm_offset:X}")
                self.datamodel = None
                return None
            
            return self.datamodel
        except Exception as e:
            print(f"DataModel error: {e}")
            return None
    
    def get_children(self, parent):
        try:
            start_ptr = self.pm.read_longlong(parent + self.offsets["Instance.ChildrenStart"])
            if not start_ptr:
                return []
            end_ptr = self.pm.read_longlong(start_ptr + self.offsets["Instance.ChildrenEnd"])
            current = self.pm.read_longlong(start_ptr)
            if not current or end_ptr < current:
                return []
            children = []
            for addr in range(current, min(end_ptr, current + 0x4000000), 0x10):
                try:
                    child = self.pm.read_longlong(addr)
                    if child:
                        children.append(child)
                except:
                    continue
            return children
        except:
            return []
    
    def get_classname(self, inst):
        try:
            cd = self.pm.read_longlong(inst + self.offsets["Instance.ClassDescriptor"])
            if not cd:
                return ""
            name_ptr = self.pm.read_longlong(cd + self.offsets["Instance.ClassName"])
            if not name_ptr:
                return ""
            return self.pm.read_string(name_ptr, 64)
        except:
            return ""
    
    def find_service(self, classname):
        dm = self.get_datamodel()
        if not dm:
            return None
        for child in self.get_children(dm):
            if self.get_classname(child) == classname:
                return child
        return None
    
    def get_local_player(self):
        if not self.players:
            self.players = self.find_service("Players")
        if not self.players:
            return None
        try:
            return self.pm.read_longlong(self.players + self.offsets["Player.LocalPlayer"])
        except:
            return None
    
    def get_all_players(self):
        if not self.players:
            self.players = self.find_service("Players")
        if not self.players:
            return []
        
        local_player = self.get_local_player()
        player_list = []
        
        for child in self.get_children(self.players):
            if self.get_classname(child) == "Player" and child != local_player:
                player_list.append(child)
        
        return player_list
    
    def get_character(self):
        lp = self.get_local_player()
        if not lp:
            return None
        try:
            char_addr = self.pm.read_longlong(lp + self.offsets["Player.ModelInstance"])
            if char_addr and char_addr != 0:
                return char_addr
        except:
            pass
        return None
    
    def get_player_character(self, player_addr):
        try:
            return self.pm.read_longlong(player_addr + self.offsets["Player.ModelInstance"])
        except:
            return None
    
    def get_humanoid(self):
        char = self.get_character()
        if not char:
            return None
        
        max_retries = 5
        for attempt in range(max_retries):
            try:
                children = self.get_children(char)
                for child in children:
                    try:
                        classname = self.get_classname(child)
                        if classname == "Humanoid":
                            return child
                    except:
                        continue
            except:
                pass
            
            if attempt < max_retries - 1:
                import time
                time.sleep(0.2)
        
        return None
    
    def speed(self, value):
        hum = self.get_humanoid()
        if hum:
            self.pm.write_float(hum + self.offsets["Humanoid.Walkspeed"], float(value))
            self.pm.write_float(hum + self.offsets["Humanoid.WalkspeedCheck"], float(value))
        else:
            raise Exception("Could not find Humanoid - Make sure your character is spawned!")
    
    def fov(self, value):
        if not self.workspace:
            self.workspace = self.find_service("Workspace")
        if not self.workspace:
            raise Exception("Could not find Workspace")
        try:
            camera = self.pm.read_longlong(self.workspace + self.offsets["Workspace.CurrentCamera"])
            if camera:
                self.pm.write_float(camera + self.offsets["Camera.FieldOfView"], float(value))
            else:
                raise Exception("Could not find Camera")
        except Exception as e:
            raise Exception(f"FOV error: {e}")
    
    def noclip(self, enabled):
        char = self.get_character()
        if not char:
            raise Exception("Could not find character")
        
        count = 0
        for child in self.get_children(char):
            classname = self.get_classname(child)
            if classname in ["Part", "MeshPart", "UnionOperation"]:
                try:
                    primitive = self.pm.read_longlong(child + self.offsets["BasePart.Primitive"])
                    if primitive:
                        flags = self.pm.read_ushort(primitive + self.offsets["Primitive.Flags"])
                        
                        if enabled:
                            flags &= ~0x8
                        else:
                            flags |= 0x8
                        
                        self.pm.write_ushort(primitive + self.offsets["Primitive.Flags"], flags)
                        count += 1
                except:
                    pass
        
        if count > 0:
            return f"Noclip {'enabled' if enabled else 'disabled'} on {count} parts"
        else:
            raise Exception("No parts found to modify")
    
    def jump(self):
        hum = self.get_humanoid()
        if hum:
            self.pm.write_bytes(hum + self.offsets["Humanoid.Jump"], b'\x01', 1)
            return "Jumping"
        else:
            raise Exception("Could not find Humanoid")
    
    def hipheight(self, value):
        hum = self.get_humanoid()
        if hum:
            self.pm.write_float(hum + self.offsets["Humanoid.HipHeight"], float(value))
            print(f"Set hipheight to {value}")
        else:
            raise Exception("Could not find Humanoid")
    
    def gravity(self, value):
        if not self.workspace:
            self.workspace = self.find_service("Workspace")
        if not self.workspace:
            raise Exception("Could not find Workspace")
        
        try:
            world_ptr = self.pm.read_longlong(self.workspace + self.offsets["Workspace.World"])
            if world_ptr:
                self.pm.write_float(world_ptr + self.offsets["World.Gravity"], float(value))
                print(f"Set gravity to {value}")
            else:
                raise Exception("Could not find World")
        except Exception as e:
            raise Exception(f"Gravity error: {e}")
    
    def fullbright(self):
        lighting = self.find_service("Lighting")
        if not lighting:
            raise Exception("Could not find Lighting")
        
        try:
            self.pm.write_float(lighting + self.offsets["Lighting.Brightness"], 2.0)
            
            self.pm.write_float(lighting + self.offsets["Lighting.Ambient"], 1.0)
            self.pm.write_float(lighting + self.offsets["Lighting.Ambient"] + 4, 1.0)
            self.pm.write_float(lighting + self.offsets["Lighting.Ambient"] + 8, 1.0)
            
            self.pm.write_float(lighting + self.offsets["Lighting.OutdoorAmbient"], 1.0)
            self.pm.write_float(lighting + self.offsets["Lighting.OutdoorAmbient"] + 4, 1.0)
            self.pm.write_float(lighting + self.offsets["Lighting.OutdoorAmbient"] + 8, 1.0)
            
            self.pm.write_float(lighting + self.offsets["Lighting.FogEnd"], 100000.0)
            self.pm.write_float(lighting + self.offsets["Lighting.FogStart"], 100000.0)
            
            self.pm.write_bytes(lighting + self.offsets["Lighting.GlobalShadows"], b'\x00', 1)
            
            print("Fullbright enabled")
        except Exception as e:
            raise Exception(f"Fullbright error: {e}")
    
    def getfov(self):
        if not self.workspace:
            self.workspace = self.find_service("Workspace")
        if not self.workspace:
            raise Exception("Could not find Workspace")
        
        try:
            camera = self.pm.read_longlong(self.workspace + self.offsets["Workspace.CurrentCamera"])
            if camera:
                fov = self.pm.read_float(camera + self.offsets["Camera.FieldOfView"])
                print(f"FOV: {fov:.1f}")
            else:
                raise Exception("Could not find Camera")
        except Exception as e:
            raise Exception(f"GetFOV error: {e}")
    
    def getgravity(self):
        if not self.workspace:
            self.workspace = self.find_service("Workspace")
        if not self.workspace:
            raise Exception("Could not find Workspace")
        
        try:
            world_ptr = self.pm.read_longlong(self.workspace + self.offsets["Workspace.World"])
            if world_ptr:
                grav = self.pm.read_float(world_ptr + self.offsets["World.Gravity"])
                print(f"Gravity: {grav:.1f}")
            else:
                raise Exception("Could not find World")
        except Exception as e:
            raise Exception(f"GetGravity error: {e}")
    
    def gethipheight(self):
        hum = self.get_humanoid()
        if hum:
            hip = self.pm.read_float(hum + self.offsets["Humanoid.HipHeight"])
            print(f"HipHeight: {hip:.2f}")
        else:
            raise Exception("Could not find Humanoid")
    
    def removefog(self):
        lighting = self.find_service("Lighting")
        if not lighting:
            raise Exception("Could not find Lighting")
        
        try:
            self.pm.write_float(lighting + self.offsets["Lighting.FogEnd"], 99999.0)
            self.pm.write_float(lighting + self.offsets["Lighting.FogStart"], 99999.0)
            print("Fog removed")
        except Exception as e:
            raise Exception(f"RemoveFog error: {e}")
    
    def gethealth(self):
        hum = self.get_humanoid()
        if hum:
            health = self.pm.read_float(hum + self.offsets["Humanoid.Health"])
            max_health = self.pm.read_float(hum + self.offsets["Humanoid.MaxHealth"])
            print(f"Health: {health:.1f} / {max_health:.1f}")
        else:
            raise Exception("Could not find Humanoid")
    
    def getpos(self):
        char = self.get_character()
        if not char:
            raise Exception("Could not find character")
        
        hrp = None
        for child in self.get_children(char):
            if self.get_classname(child) == "Part":
                try:
                    name_container = self.pm.read_longlong(child + self.offsets["Instance.NameContainer"])
                    if name_container:
                        name_ptr = self.pm.read_longlong(name_container + self.offsets["Instance.Name"])
                        if name_ptr:
                            name = self.pm.read_string(name_ptr, 64)
                            if name == "HumanoidRootPart":
                                hrp = child
                                break
                except:
                    pass
        
        if not hrp:
            raise Exception("Could not find HumanoidRootPart")
        
        primitive = self.pm.read_longlong(hrp + self.offsets["BasePart.Primitive"])
        if primitive:
            x = self.pm.read_float(primitive + self.offsets["Primitive.Position"])
            y = self.pm.read_float(primitive + self.offsets["Primitive.Position"] + 4)
            z = self.pm.read_float(primitive + self.offsets["Primitive.Position"] + 8)
            print(f"Position: ({x:.2f}, {y:.2f}, {z:.2f})")
        else:
            raise Exception("Could not read position")
    
    def getwalkspeed(self):
        hum = self.get_humanoid()
        if hum:
            speed = self.pm.read_float(hum + self.offsets["Humanoid.Walkspeed"])
            print(f"Walkspeed: {speed}")
        else:
            raise Exception("Could not find Humanoid")
    
    def getjumppower(self):
        hum = self.get_humanoid()
        if hum:
            power = self.pm.read_float(hum + self.offsets["Humanoid.JumpPower"])
            print(f"JumpPower: {power}")
        else:
            raise Exception("Could not find Humanoid")
    
    def keyboard_press(self, key):
        VK_CODES = {
            "w": 0x57, "a": 0x41, "s": 0x53, "d": 0x44,
            "space": 0x20, "shift": 0x10, "ctrl": 0x11, "alt": 0x12,
            "e": 0x45, "q": 0x51, "r": 0x52, "f": 0x46,
            "n": 0x4E, "m": 0x4D, "b": 0x42, "v": 0x56,
            "g": 0x47, "h": 0x48, "j": 0x4A, "k": 0x4B,
            "l": 0x4C, "p": 0x50, "t": 0x54, "y": 0x59,
            "u": 0x55, "i": 0x49, "o": 0x4F, "x": 0x58,
            "c": 0x43, "z": 0x5A,
            "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
            "5": 0x35, "6": 0x36, "7": 0x37, "8": 0x38,
            "9": 0x39, "0": 0x30, "tab": 0x09, "enter": 0x0D,
            "esc": 0x1B, "backspace": 0x08, "delete": 0x2E
        }
        
        key_lower = str(key).lower()
        if key_lower not in VK_CODES:
            raise Exception(f"Unknown key: {key}")
        
        vk_code = VK_CODES[key_lower]
        
        user32 = windll.user32
        roblox_window = user32.FindWindowA(None, b"Roblox")
        
        if not roblox_window:
            raise Exception("Roblox window not found")
        
        WM_KEYDOWN = 0x0100
        WM_KEYUP = 0x0101
        
        user32.PostMessageA(roblox_window, WM_KEYDOWN, vk_code, 0)
        time.sleep(0.05)
        user32.PostMessageA(roblox_window, WM_KEYUP, vk_code, 0)
        
        print(f"Pressed key: {key}")
    
    def keybind(self, key, function, *args):
        VK_CODES = {
            "n": 0x4E, "m": 0x4D, "b": 0x42, "v": 0x56,
            "g": 0x47, "h": 0x48, "j": 0x4A, "k": 0x4B,
            "l": 0x4C, "p": 0x50, "t": 0x54, "y": 0x59
        }
        
        key_lower = str(key).lower()
        if key_lower not in VK_CODES:
            raise Exception(f"Keybind not supported for key: {key}")
        
        vk_code = VK_CODES[key_lower]
        user32 = windll.user32
        
        last_state = False
        while True:
            if self.parent and self.parent.stop_execution:
                print(f"Keybind stopped")
                break
            
            current_state = user32.GetAsyncKeyState(vk_code) & 0x8000
            
            if current_state and not last_state:
                try:
                    function(*args)
                except Exception as e:
                    print(f"Keybind error: {e}")
            
            last_state = current_state
            time.sleep(0.05)
    
    def maxzoom(self, value):
        lp = self.get_local_player()
        if not lp:
            raise Exception("Could not find LocalPlayer")
        
        try:
            self.pm.write_float(lp + self.offsets["Player.MaxZoomDistance"], float(value))
            print(f"Set max zoom to {value}")
        except Exception as e:
            raise Exception(f"MaxZoom error: {e}")
    
    def fling(self, player_name=None):
        char = self.get_character()
        if not char:
            raise Exception("Could not find character")
        
        hrp = None
        for child in self.get_children(char):
            if self.get_classname(child) == "Part":
                try:
                    name_container = self.pm.read_longlong(child + self.offsets["Instance.NameContainer"])
                    if name_container:
                        name_ptr = self.pm.read_longlong(name_container + self.offsets["Instance.Name"])
                        if name_ptr:
                            name = self.pm.read_string(name_ptr, 64)
                            if name == "HumanoidRootPart":
                                hrp = child
                                break
                except:
                    pass
        
        if not hrp:
            raise Exception("Could not find HumanoidRootPart")
        
        primitive = self.pm.read_longlong(hrp + self.offsets["BasePart.Primitive"])
        if not primitive:
            raise Exception("Could not read HumanoidRootPart primitive")
        
        if player_name:
            if not self.players:
                self.players = self.find_service("Players")
            if not self.players:
                raise Exception("Could not find Players service")
            
            target_player = None
            for child in self.get_children(self.players):
                if self.get_classname(child) == "Player":
                    try:
                        name_container = self.pm.read_longlong(child + self.offsets["Instance.NameContainer"])
                        if name_container:
                            name_ptr = self.pm.read_longlong(name_container + self.offsets["Instance.Name"])
                            if name_ptr:
                                name = self.pm.read_string(name_ptr, 64)
                                if name.lower() == player_name.lower():
                                    target_player = child
                                    break
                    except:
                        pass
            
            if not target_player:
                raise Exception(f"Could not find player '{player_name}'")
            
            target_char = self.get_player_character(target_player)
            if not target_char:
                raise Exception(f"Could not find {player_name}'s character")
            
            target_hrp = None
            for child in self.get_children(target_char):
                if self.get_classname(child) == "Part":
                    try:
                        name_container = self.pm.read_longlong(child + self.offsets["Instance.NameContainer"])
                        if name_container:
                            name_ptr = self.pm.read_longlong(name_container + self.offsets["Instance.Name"])
                            if name_ptr:
                                name = self.pm.read_string(name_ptr, 64)
                                if name == "HumanoidRootPart":
                                    target_hrp = child
                                    break
                    except:
                        pass
            
            if not target_hrp:
                raise Exception(f"Could not find {player_name}'s HumanoidRootPart")
            
            target_primitive = self.pm.read_longlong(target_hrp + self.offsets["BasePart.Primitive"])
            if not target_primitive:
                raise Exception("Could not read target primitive")
            
            target_x = self.pm.read_float(target_primitive + self.offsets["Primitive.Position"])
            target_y = self.pm.read_float(target_primitive + self.offsets["Primitive.Position"] + 4)
            target_z = self.pm.read_float(target_primitive + self.offsets["Primitive.Position"] + 8)
            
            my_x = self.pm.read_float(primitive + self.offsets["Primitive.Position"])
            my_y = self.pm.read_float(primitive + self.offsets["Primitive.Position"] + 4)
            my_z = self.pm.read_float(primitive + self.offsets["Primitive.Position"] + 8)
            
            direction_x = target_x - my_x
            direction_y = target_y - my_y
            direction_z = target_z - my_z
            
            magnitude = (direction_x**2 + direction_y**2 + direction_z**2)**0.5
            if magnitude > 0:
                direction_x /= magnitude
                direction_y /= magnitude
                direction_z /= magnitude
            
            velocity = 200.0
            vel_x = direction_x * velocity
            vel_y = direction_y * velocity
            vel_z = direction_z * velocity
        else:
            vel_x = 0.0
            vel_y = 200.0
            vel_z = 0.0
        
        print("Flinging...")
        for _ in range(10):
            if self.parent and self.parent.stop_execution:
                break
            
            try:
                self.pm.write_float(primitive + self.offsets["Primitive.AssemblyLinearVelocity"], vel_x)
                self.pm.write_float(primitive + self.offsets["Primitive.AssemblyLinearVelocity"] + 4, vel_y)
                self.pm.write_float(primitive + self.offsets["Primitive.AssemblyLinearVelocity"] + 8, vel_z)
                
                self.pm.write_float(primitive + self.offsets["Primitive.AssemblyAngularVelocity"], 50.0)
                self.pm.write_float(primitive + self.offsets["Primitive.AssemblyAngularVelocity"] + 4, 50.0)
                self.pm.write_float(primitive + self.offsets["Primitive.AssemblyAngularVelocity"] + 8, 50.0)
            except:
                pass
            
            time.sleep(0.01)
        
        try:
            self.pm.write_float(primitive + self.offsets["Primitive.AssemblyLinearVelocity"], 0.0)
            self.pm.write_float(primitive + self.offsets["Primitive.AssemblyLinearVelocity"] + 4, 0.0)
            self.pm.write_float(primitive + self.offsets["Primitive.AssemblyLinearVelocity"] + 8, 0.0)
            
            self.pm.write_float(primitive + self.offsets["Primitive.AssemblyAngularVelocity"], 0.0)
            self.pm.write_float(primitive + self.offsets["Primitive.AssemblyAngularVelocity"] + 4, 0.0)
            self.pm.write_float(primitive + self.offsets["Primitive.AssemblyAngularVelocity"] + 8, 0.0)
        except:
            pass
        
        if player_name:
            print(f"Flung {player_name}!")
        else:
            print("Fling complete!")
    
    def userid(self):
        """Get local player UserId"""
        lp = self.get_local_player()
        if not lp:
            raise Exception("Could not find LocalPlayer")
        
        try:
            user_id = self.pm.read_longlong(lp + self.offsets["Player.UserId"])
            print(f"UserId: {user_id}")
            return user_id
        except Exception as e:
            raise Exception(f"UserId error: {e}")
    
    def accountage(self):
        """Get local player AccountAge in days"""
        lp = self.get_local_player()
        if not lp:
            raise Exception("Could not find LocalPlayer")
        
        try:
            account_age = self.pm.read_int(lp + self.offsets["Player.AccountAge"])
            years = account_age // 365
            print(f"Account Age: {account_age} days ({years} years)")
            return account_age
        except Exception as e:
            raise Exception(f"AccountAge error: {e}")
    
    def debug(self):
        print(f"Base Address: 0x{self.pm.base_address:X}")
        
        print(f"FakeDataModel.Pointer offset: {hex(self.offsets.get('FakeDataModel.Pointer', 0))}")
        print(f"FakeDataModel.RealDataModel offset: {hex(self.offsets.get('FakeDataModel.RealDataModel', 0))}")
        
        dm = self.get_datamodel()
        print(f"DataModel: {hex(dm) if dm else 'None'}")
        
        lp = self.get_local_player()
        print(f"LocalPlayer: {hex(lp) if lp else 'None'}")
        
        char = self.get_character()
        print(f"Character: {hex(char) if char else 'None'}")
        
        if char:
            children = self.get_children(char)
            print(f"Character children count: {len(children)}")
            for child in children[:10]:
                try:
                    name = self.get_classname(child)
                    print(f"  - {name}")
                except:
                    print(f"  - Failed to read")
        
        hum = self.get_humanoid()
        print(f"Humanoid: {hex(hum) if hum else 'None'}")

class LineNumberText(tk.Frame):
    def __init__(self, parent, custom_font, **kwargs):
        tk.Frame.__init__(self, parent, bg="#1e1e1e")
        
        self.text = tk.Text(self, wrap="none", bg="#1e1e1e", fg="#d4d4d4", 
                           insertbackground="#ffffff", selectbackground="#264f78",
                           font=custom_font, padx=10, pady=0, 
                           relief="flat", bd=0, undo=True, maxundo=-1, **kwargs)
        self.text.pack(side="right", fill="both", expand=True)
        
        self.linenumbers = tk.Canvas(self, width=40, bg="#1e1e1e", 
                                     highlightthickness=0, bd=0)
        self.linenumbers.pack(side="left", fill="y")
        
        self.line_font = tkfont.Font(family=custom_font[0], size=custom_font[1])
        
        self.autocomplete_words = ["speed", "fov", "noclip", "jump", "hipheight", "gravity", "fullbright", "removefog",
                                   "gethealth", "getpos", "keyboard_press", "stop_execution", "keybind", "overlay", "maxzoom", "fling",
                                   "userid", "accountage",
                                   "print", "time", "def", "class", "import", "from", "if", "else", "elif", 
                                   "for", "while", "return", "try", "except", "range", "len", "True", "False", "break"]
        self.autocomplete_window = None
        self.autocomplete_listbox = None
        self.current_word = ""
        self.update_pending = False
        
        self.text.bind("<KeyRelease>", self.on_key_release)
        self.text.bind("<KeyPress>", self.on_key_press)
        self.text.bind("<MouseWheel>", self.on_scroll)
        self.linenumbers.bind("<MouseWheel>", self.on_scroll)
        self.text.bind("<Tab>", self.on_tab)
        self.text.bind("<Return>", self.on_return)
        self.text.bind("<Up>", self.navigate_autocomplete)
        self.text.bind("<Down>", self.navigate_autocomplete)
        self.text.bind("<Escape>", lambda e: self.hide_autocomplete())
        self.text.bind("<space>", lambda e: self.hide_autocomplete())
        self.text.bind("<Button-1>", self.on_click)
        self.text.bind("<Double-Button-1>", self.on_double_click)
        self.text.bind("<FocusOut>", lambda e: self.hide_autocomplete())
        self.text.bind("<Control-z>", self.undo)
        self.text.bind("<Control-y>", self.redo)
        self.text.bind("<Control-s>", self.on_save)
        
        self.save_callback = None
        
        self.update_linenumbers()
        self.setup_syntax()
    
    def on_return(self, event):
        if self.autocomplete_window and self.autocomplete_listbox:
            result = self.complete_word(event)
            if result == "break":
                return "break"
        
        cursor_pos = self.text.index("insert")
        line_num = int(cursor_pos.split('.')[0])
        
        if line_num > 0:
            prev_line = self.text.get(f"{line_num}.0", f"{line_num}.end")
            indent = len(prev_line) - len(prev_line.lstrip())
            
            if prev_line.rstrip().endswith(':'):
                indent += 4
            
            self.text.insert("insert", "\n" + " " * indent)
            
            if not self.update_pending:
                self.update_pending = True
                self.text.after(10, self.delayed_update)
            
            return "break"
        
        if not self.update_pending:
            self.update_pending = True
            self.text.after(10, self.delayed_update)
        return None
    
    def on_tab(self, event):
        if self.autocomplete_window and self.autocomplete_listbox:
            return self.complete_word(event)
        
        self.text.insert("insert", "    ")
        return "break"
    
    def on_click(self, event):
        self.hide_autocomplete()
        return None
    
    def on_double_click(self, event):
        self.hide_autocomplete()
        
        try:
            cursor_pos = self.text.index("insert")
            line_start = f"{cursor_pos.split('.')[0]}.0"
            line_end = f"{cursor_pos.split('.')[0]}.end"
            line_text = self.text.get(line_start, line_end)
            
            col = int(cursor_pos.split('.')[1])
            
            if col >= len(line_text):
                return "break"
            
            char = line_text[col]
            if not (char.isalnum() or char == '_'):
                if col > 0:
                    col -= 1
                    char = line_text[col]
            
            if not (char.isalnum() or char == '_'):
                return "break"
            
            start = col
            while start > 0 and (line_text[start - 1].isalnum() or line_text[start - 1] in ('_', '.')):
                start -= 1
            
            end = col
            while end < len(line_text) and (line_text[end].isalnum() or line_text[end] in ('_', '.')):
                end += 1
            
            word_start = f"{cursor_pos.split('.')[0]}.{start}"
            word_end = f"{cursor_pos.split('.')[0]}.{end}"
            
            self.text.tag_remove("sel", "1.0", "end")
            self.text.tag_add("sel", word_start, word_end)
            self.text.mark_set("insert", word_end)
            
            return "break"
        except:
            return "break"
    
    def on_key_press(self, event):
        if event.keysym == "Return":
            if not self.update_pending:
                self.update_pending = True
                self.text.after(10, self.delayed_update)
    
    def undo(self, event=None):
        try:
            self.text.edit_undo()
            self.update_linenumbers()
        except:
            pass
        return "break"
    
    def redo(self, event=None):
        try:
            self.text.edit_redo()
            self.update_linenumbers()
        except:
            pass
        return "break"
    
    def on_save(self, event=None):
        if self.save_callback:
            self.save_callback()
        return "break"
    
    def set_save_callback(self, callback):
        self.save_callback = callback
    
    def get_current_word(self):
        try:
            cursor_pos = self.text.index("insert")
            line_start = f"{cursor_pos.split('.')[0]}.0"
            line_text = self.text.get(line_start, cursor_pos)
            
            words = re.findall(r'\w+', line_text)
            if words:
                return words[-1]
        except:
            pass
        return ""
    
    def show_autocomplete(self, word):
        if len(word) < 1:
            self.hide_autocomplete()
            return
        
        matches = [w for w in self.autocomplete_words if w.startswith(word) and w != word]
        if not matches:
            self.hide_autocomplete()
            return
        
        if self.autocomplete_window is None:
            self.autocomplete_window = tk.Toplevel(self.text)
            self.autocomplete_window.wm_overrideredirect(True)
            self.autocomplete_window.wm_attributes("-topmost", True)
            
            self.autocomplete_listbox = tk.Listbox(
                self.autocomplete_window,
                bg="#2d2d2d",
                fg="#cccccc",
                selectbackground="#094771",
                relief="solid",
                bd=1,
                font=("Consolas", 9),
                height=min(5, len(matches)),
                width=15,
                highlightthickness=0,
                activestyle='none'
            )
            self.autocomplete_listbox.pack()
        
        self.autocomplete_listbox.delete(0, tk.END)
        for match in matches:
            self.autocomplete_listbox.insert(tk.END, match)
        
        self.autocomplete_listbox.config(height=min(5, len(matches)))
        
        if matches:
            self.autocomplete_listbox.selection_set(0)
            self.autocomplete_listbox.activate(0)
        
        try:
            bbox = self.text.bbox("insert")
            if bbox:
                x = bbox[0] + self.text.winfo_rootx()
                y = bbox[1] + bbox[3] + self.text.winfo_rooty()
                self.autocomplete_window.wm_geometry(f"+{x}+{y}")
        except:
            self.hide_autocomplete()
    
    def hide_autocomplete(self):
        if self.autocomplete_window:
            try:
                self.autocomplete_window.destroy()
            except:
                pass
            self.autocomplete_window = None
            self.autocomplete_listbox = None
    
    def complete_word(self, event):
        if event.keysym == "Return" and not self.autocomplete_window:
            return None
            
        if self.autocomplete_window and self.autocomplete_listbox:
            selection = self.autocomplete_listbox.curselection()
            if selection:
                selected_word = self.autocomplete_listbox.get(selection[0])
                
                cursor_pos = self.text.index("insert")
                line_start = f"{cursor_pos.split('.')[0]}.0"
                line_text = self.text.get(line_start, cursor_pos)
                
                words = re.findall(r'\w+', line_text)
                if words:
                    current_word = words[-1]
                    word_start = cursor_pos.split('.')[0] + '.' + str(int(cursor_pos.split('.')[1]) - len(current_word))
                    self.text.delete(word_start, cursor_pos)
                    self.text.insert(word_start, selected_word)
                
                self.hide_autocomplete()
                return "break"
        elif event.keysym == "Tab":
            return "break"
        return None
    
    def navigate_autocomplete(self, event):
        if self.autocomplete_window and self.autocomplete_listbox:
            current = self.autocomplete_listbox.curselection()
            if current:
                index = current[0]
                if event.keysym == "Down":
                    index = min(index + 1, self.autocomplete_listbox.size() - 1)
                elif event.keysym == "Up":
                    index = max(index - 1, 0)
                
                self.autocomplete_listbox.selection_clear(0, tk.END)
                self.autocomplete_listbox.selection_set(index)
                self.autocomplete_listbox.activate(index)
                self.autocomplete_listbox.see(index)
            return "break"
        return None
    
    def on_key_release(self, event):
        if event.keysym not in ["Up", "Down", "Left", "Right", "Return", "Tab", "Escape", "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R"]:
            word = self.get_current_word()
            self.current_word = word
            self.show_autocomplete(word)
        
        if not self.update_pending:
            self.update_pending = True
            self.text.after(50, self.delayed_update)
    
    def delayed_update(self):
        self.update_pending = False
        self.update_linenumbers()
    
    def setup_syntax(self):
        # Vibrant modern color scheme
        self.text.tag_configure("keyword", foreground="#FF6B9D")  # Pink for keywords
        self.text.tag_configure("string", foreground="#98C379")   # Green for strings
        self.text.tag_configure("number", foreground="#D19A66")   # Orange for numbers
        self.text.tag_configure("comment", foreground="#5C6370")  # Gray for comments
        self.text.tag_configure("function", foreground="#61AFEF") # Blue for functions
        self.text.tag_configure("boolean", foreground="#C678DD")  # Purple for true/false
    
    def highlight_syntax(self):
        content = self.text.get("1.0", "end-1c")
        if len(content) > 5000:
            return
        
        # Clear all tags
        self.text.tag_remove("keyword", "1.0", "end")
        self.text.tag_remove("string", "1.0", "end")
        self.text.tag_remove("number", "1.0", "end")
        self.text.tag_remove("comment", "1.0", "end")
        self.text.tag_remove("function", "1.0", "end")
        self.text.tag_remove("boolean", "1.0", "end")
        
        # Luau keywords
        keywords = ["local", "function", "if", "then", "else", "elseif", "end", "for", "while", "do", "repeat", "until", "return", "break", "in"]
        
        # Luau functions
        functions = ["speed", "fov", "noclip", "jump", "hipheight", "gravity", "fullbright", "removefog",
                    "gethealth", "getpos", "keyboard_press", "print", "wait", "overlay", "maxzoom", "fling",
                    "userid", "accountage", "removefog", "tostring", "tonumber", "type"]
        
        # Highlight keywords
        for kw in keywords:
            start = "1.0"
            while True:
                pos = self.text.search(r'\m' + kw + r'\M', start, stopindex="end", regexp=True)
                if not pos:
                    break
                end = f"{pos}+{len(kw)}c"
                self.text.tag_add("keyword", pos, end)
                start = end
        
        # Highlight booleans (true/false)
        for bool_val in ["true", "false", "nil"]:
            start = "1.0"
            while True:
                pos = self.text.search(r'\m' + bool_val + r'\M', start, stopindex="end", regexp=True)
                if not pos:
                    break
                end = f"{pos}+{len(bool_val)}c"
                self.text.tag_add("boolean", pos, end)
                start = end
        
        # Highlight functions
        for fn in functions:
            start = "1.0"
            while True:
                pos = self.text.search(fn + "(", start, stopindex="end")
                if not pos:
                    break
                end = f"{pos}+{len(fn)}c"
                self.text.tag_add("function", pos, end)
                start = end
        
        # Highlight strings (both single and double quotes)
        for match in re.finditer(r'["\'].*?["\']', content):
            start_idx = f"1.0+{match.start()}c"
            end_idx = f"1.0+{match.end()}c"
            self.text.tag_add("string", start_idx, end_idx)
        
        # Highlight numbers
        for match in re.finditer(r'\b\d+\.?\d*\b', content):
            start_idx = f"1.0+{match.start()}c"
            end_idx = f"1.0+{match.end()}c"
            self.text.tag_add("number", start_idx, end_idx)
        
        # Highlight Luau comments (-- style)
        lines = content.split('\n')
        char_pos = 0
        for line in lines:
            if '--' in line:
                comment_start = line.find('--')
                start_idx = f"1.0+{char_pos + comment_start}c"
                end_idx = f"1.0+{char_pos + len(line)}c"
                self.text.tag_add("comment", start_idx, end_idx)
            char_pos += len(line) + 1  # +1 for newline
    
    def on_scroll(self, event):
        self.text.yview_scroll(int(-1*(event.delta/120)), "units")
        if not self.update_pending:
            self.update_pending = True
            self.text.after(50, self.delayed_update)
        return "break"
    
    def update_linenumbers(self, event=None):
        self.linenumbers.delete("all")
        i = self.text.index("@0,0")
        count = 0
        while count < 100:
            dline = self.text.dlineinfo(i)
            if dline is None:
                break
            y = dline[1]
            linenum = str(i).split(".")[0]
            self.linenumbers.create_text(35, y, anchor="ne", text=linenum, 
                                        fill="#858585", font=self.line_font)
            i = self.text.index("%s+1line" % i)
            count += 1
        self.highlight_syntax()

class OverlayUI:
    def __init__(self, parent):
        self.parent = parent
        self.overlay = None
        self.visible = False
        self.labels = {}
        self.update_thread = None
        self.running = False
        self.drag_start_x = 0
        self.drag_start_y = 0
        self.monitor_thread = None
        self.dragging = False
        
    def create_overlay(self):
        if self.overlay:
            return
        
        self.overlay = tk.Toplevel()
        self.overlay.title("dotdev")
        self.overlay.overrideredirect(True)
        self.overlay.configure(bg='#1e1e1e')
        
        container = tk.Frame(self.overlay, bg='#1e1e1e', highlightbackground='#2d2d2d', highlightthickness=1)
        container.pack(fill='both', expand=True)
        
        title_bar = tk.Frame(container, bg='#2d2d2d', height=25, cursor='fleur')
        title_bar.pack(fill='x')
        title_bar.pack_propagate(False)
        
        title = tk.Label(title_bar, text="dotdev", bg='#2d2d2d', fg='#4ec9b0',
                        font=('Consolas', 9, 'bold'), cursor='fleur')
        title.pack(side='left', padx=8, pady=4)
        
        close_btn = tk.Label(title_bar, text="✕", bg='#2d2d2d', fg='#cccccc',
                            font=('Consolas', 10, 'bold'), cursor='hand2', padx=8)
        close_btn.pack(side='right')
        close_btn.bind('<Button-1>', lambda e: self.toggle_visibility())
        close_btn.bind('<Enter>', lambda e: close_btn.config(bg='#ff4444', fg='#ffffff'))
        close_btn.bind('<Leave>', lambda e: close_btn.config(bg='#2d2d2d', fg='#cccccc'))
        
        title_bar.bind('<Button-1>', self.start_drag)
        title_bar.bind('<B1-Motion>', self.do_drag)
        title_bar.bind('<ButtonRelease-1>', self.stop_drag)
        title.bind('<Button-1>', self.start_drag)
        title.bind('<B1-Motion>', self.do_drag)
        title.bind('<ButtonRelease-1>', self.stop_drag)
        
        stats_frame = tk.Frame(container, bg='#1e1e1e')
        stats_frame.pack(fill='both', expand=True, padx=8, pady=8)
        
        self.labels['speed'] = self.create_stat(stats_frame, "Speed", "--")
        self.labels['jump'] = self.create_stat(stats_frame, "Jump", "--")
        self.labels['health'] = self.create_stat(stats_frame, "Health", "--")
        self.labels['fov'] = self.create_stat(stats_frame, "FOV", "--")
        
        hint = tk.Label(container, text="INSERT to toggle", bg='#1e1e1e', fg='#666666',
                       font=('Consolas', 7))
        hint.pack(pady=(0, 5))
        
        self.overlay.geometry("180x150+10+10")
        self.overlay.withdraw()
        self.visible = False
        self.dragging = False
        
    def start_drag(self, event):
        self.drag_start_x = event.x
        self.drag_start_y = event.y
        self.dragging = True
    
    def do_drag(self, event):
        if self.dragging:
            x = self.overlay.winfo_x() + event.x - self.drag_start_x
            y = self.overlay.winfo_y() + event.y - self.drag_start_y
            self.overlay.geometry(f"+{x}+{y}")
    
    def stop_drag(self, event):
        self.dragging = False
    
    def create_stat(self, parent, label_text, value):
        frame = tk.Frame(parent, bg='#1e1e1e')
        frame.pack(fill='x', pady=2)
        
        label = tk.Label(frame, text=f"{label_text}:", bg='#1e1e1e', fg='#888888',
                        font=('Consolas', 9), width=8, anchor='w')
        label.pack(side='left')
        
        value_label = tk.Label(frame, text=value, bg='#1e1e1e', fg='#4ec9b0',
                              font=('Consolas', 9, 'bold'), anchor='e')
        value_label.pack(side='right', fill='x', expand=True)
        
        return value_label
    
    def toggle_visibility(self):
        if not self.overlay:
            self.create_overlay()
        
        if self.visible:
            self.overlay.withdraw()
            self.visible = False
            self.running = False
            self.dragging = False
            print("Overlay hidden")
        else:
            self.position_over_roblox()
            self.overlay.deiconify()
            self.visible = True
            if not self.running:
                self.running = True
                self.update_thread = threading.Thread(target=self.update_stats, daemon=True)
                self.update_thread.start()
                self.monitor_thread = threading.Thread(target=self.monitor_z_order, daemon=True)
                self.monitor_thread.start()
            print("Overlay visible")
    
    def position_over_roblox(self):
        try:
            hwnd = win32gui.FindWindow(None, "Roblox")
            if hwnd:
                rect = win32gui.GetWindowRect(hwnd)
                x, y = rect[0] + 10, rect[1] + 40
                self.overlay.geometry(f"+{x}+{y}")
        except:
            pass
    
    def monitor_z_order(self):
        GWL_HWNDPARENT = -8
        HWND_NOTOPMOST = -2
        SWP_NOSIZE = 0x0001
        SWP_NOMOVE = 0x0002
        SWP_NOACTIVATE = 0x0010
        
        while self.running and self.visible:
            try:
                roblox_hwnd = win32gui.FindWindow(None, "Roblox")
                if roblox_hwnd:
                    self.overlay.update()
                    overlay_hwnd = windll.user32.GetParent(self.overlay.winfo_id())
                    if not overlay_hwnd:
                        overlay_hwnd = self.overlay.winfo_id()
                    
                    foreground = win32gui.GetForegroundWindow()
                    
                    if foreground == roblox_hwnd and not self.dragging:
                        windll.user32.SetWindowPos(
                            overlay_hwnd, 
                            roblox_hwnd,
                            0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
                        )
                    elif not self.dragging:
                        windll.user32.SetWindowPos(
                            overlay_hwnd,
                            HWND_NOTOPMOST,
                            0, 0, 0, 0,
                            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
                        )
                else:
                    self.overlay.withdraw()
                    self.visible = False
                    self.running = False
                    print("Roblox closed, overlay hidden")
            except:
                pass
            time.sleep(0.1)
    
    def update_stats(self):
        while self.running and self.visible:
            try:
                if self.parent.funcs:
                    hum = self.parent.funcs.get_humanoid()
                    if hum:
                        speed = self.parent.funcs.pm.read_float(hum + self.parent.funcs.offsets["Humanoid.Walkspeed"])
                        jump = self.parent.funcs.pm.read_float(hum + self.parent.funcs.offsets["Humanoid.JumpPower"])
                        health = self.parent.funcs.pm.read_float(hum + self.parent.funcs.offsets["Humanoid.Health"])
                        
                        self.labels['speed'].config(text=f"{speed:.0f}")
                        self.labels['jump'].config(text=f"{jump:.0f}")
                        self.labels['health'].config(text=f"{health:.0f}")
                    
                    ws = self.parent.funcs.workspace
                    if not ws:
                        ws = self.parent.funcs.find_service("Workspace")
                    if ws:
                        camera = self.parent.funcs.pm.read_longlong(ws + self.parent.funcs.offsets["Workspace.CurrentCamera"])
                        if camera:
                            fov = self.parent.funcs.pm.read_float(camera + self.parent.funcs.offsets["Camera.FieldOfView"])
                            self.labels['fov'].config(text=f"{fov:.0f}")
            except:
                pass
            
            time.sleep(0.1)

class RobloxMemEditor:
    def __init__(self):
        self.win = tk.Tk()
        self.win.title("dotdev")
        self.win.geometry("900x600")
        self.win.resizable(False, False)
        self.win.configure(bg="#1e1e1e")
        
        try:
            icon_path = os.path.join("assets", "icon.ico")
            if os.path.exists(icon_path):
                self.win.iconbitmap(icon_path)
        except:
            pass
        
        self.pm = None
        self.offsets = Offsets()
        self.funcs = None
        self.execution_thread = None
        self.stop_execution = False
        
        # Try to use JetBrains Mono font, fallback to Consolas
        try:
            import tkinter.font as tkfont
            available_fonts = list(tkfont.families())
            if "JetBrains Mono" in available_fonts:
                self.editor_font = ("JetBrains Mono", 10)
                self.console_font = ("JetBrains Mono", 9)
                self.button_font = ("JetBrains Mono", 9)
                self.script_font = ("JetBrains Mono", 9)
            elif "Cascadia Code" in available_fonts:
                self.editor_font = ("Cascadia Code", 10)
                self.console_font = ("Cascadia Code", 9)
                self.button_font = ("Cascadia Code", 9)
                self.script_font = ("Cascadia Code", 9)
            elif "Fira Code" in available_fonts:
                self.editor_font = ("Fira Code", 10)
                self.console_font = ("Fira Code", 9)
                self.button_font = ("Fira Code", 9)
                self.script_font = ("Fira Code", 9)
            else:
                self.editor_font = ("Consolas", 10)
                self.console_font = ("Consolas", 9)
                self.button_font = ("Consolas", 9)
                self.script_font = ("Consolas", 9)
        except:
            self.editor_font = ("Consolas", 10)
            self.console_font = ("Consolas", 9)
            self.button_font = ("Consolas", 9)
            self.script_font = ("Consolas", 9)
        
        main_container = tk.Frame(self.win, bg="#1e1e1e")
        main_container.pack(fill="both", expand=True)
        
        left_panel = tk.Frame(main_container, bg="#1e1e1e")
        left_panel.pack(side="left", fill="both", expand=True, padx=5, pady=5)
        
        self.editor = LineNumberText(left_panel, self.editor_font, height=20)
        self.editor.pack(fill="both", expand=True, pady=(0, 5))
        self.editor.set_save_callback(self.save_script)
        
        bottom_section = tk.Frame(left_panel, bg="#1e1e1e")
        bottom_section.pack(fill="both")
        
        button_panel = tk.Frame(bottom_section, bg="#1e1e1e")
        button_panel.pack(side="left", fill="y", padx=(0, 5))
        
        btn_style = {
            "bg": "#2d2d2d",
            "fg": "#cccccc",
            "activebackground": "#3a3a3a",
            "activeforeground": "#ffffff",
            "relief": "solid",
            "bd": 1,
            "width": 12,
            "font": self.button_font,
            "highlightthickness": 1,
            "highlightbackground": "#1a1a1a",
            "highlightcolor": "#1a1a1a"
        }
        
        execute_btn = tk.Button(button_panel, text="Execute", command=self.execute, **btn_style)
        execute_btn.pack(pady=2)
        
        stop_btn = tk.Button(button_panel, text="Stop", command=self.stop_script, **btn_style)
        stop_btn.pack(pady=2)
        
        load_btn = tk.Button(button_panel, text="Save", command=self.save_script, **btn_style)
        load_btn.pack(pady=2)
        
        kill_btn = tk.Button(button_panel, text="Kill", command=self.kill_roblox, **btn_style)
        kill_btn.pack(pady=2)
        
        console_frame = tk.Frame(bottom_section, bg="#1e1e1e")
        console_frame.pack(side="left", fill="both", expand=True)
        
        self.console = tk.Text(console_frame, height=6, bg="#2d2d2d", fg="#888888",
                              font=self.console_font, relief="solid", bd=1, padx=5, pady=5,
                              highlightthickness=0, state='disabled', wrap='word')
        self.console.pack(fill="both", expand=True)
        self.console.tag_configure("normal", foreground="#888888")
        self.console.tag_configure("print", foreground="#ffffff")
        self.console.tag_configure("error", foreground="#ff4444")
        self.console.tag_configure("success", foreground="#4ec9b0")
        
        separator = tk.Frame(main_container, bg="#3e3e3e", width=1)
        separator.pack(side="left", fill="y", padx=5)
        
        right_panel = tk.Frame(main_container, bg="#1e1e1e", width=240)
        right_panel.pack(side="right", fill="both", padx=5, pady=5)
        right_panel.pack_propagate(False)
        
        self.scripts_frame = tk.Frame(right_panel, bg="#1e1e1e")
        self.scripts_frame.pack(fill="both", expand=True, padx=0, pady=0)
        
        self.scripts = {}
        self.script_counter = 1
        self.renaming_label = None
        self.selected_script = None
        self.load_scripts()
        
        self.overlay_ui = OverlayUI(self)
        
        self.win.bind("<Insert>", lambda e: self.toggle_overlay_from_main())
        
        self.attach_to_roblox()
    
    def toggle_overlay_from_main(self):
        self.overlay_ui.toggle_visibility()
    
    def load_scripts(self):
        import os
        import json
        
        if not os.path.exists("scripts"):
            os.makedirs("scripts")
        
        scripts_file = os.path.join("scripts", "saved_scripts.json")
        if os.path.exists(scripts_file):
            try:
                with open(scripts_file, "r") as f:
                    self.scripts = json.load(f)
            except:
                self.scripts = {}
        
        self.refresh_script_list()
    
    def save_scripts(self):
        import os
        import json
        
        if not os.path.exists("scripts"):
            os.makedirs("scripts")
        
        scripts_file = os.path.join("scripts", "saved_scripts.json")
        with open(scripts_file, "w") as f:
            json.dump(self.scripts, f, indent=2)
    
    def refresh_script_list(self):
        for widget in self.scripts_frame.winfo_children():
            widget.destroy()
        
        for name, code in self.scripts.items():
            container = tk.Frame(self.scripts_frame, bg="#1e1e1e")
            container.pack(fill="x", pady=0, padx=3)
            
            script_btn = tk.Label(
                container,
                text=name,
                bg="#1e1e1e",
                fg="#cccccc",
                font=self.script_font,
                anchor="w",
                padx=4,
                pady=2,
                cursor="hand2"
            )
            script_btn.pack(fill="x")
            
            script_btn.bind("<Double-Button-1>", lambda e, n=name: self.load_script(n))
            script_btn.bind("<Button-1>", lambda e, c=container, btn=script_btn, n=name: self.select_script(c, btn, n))
            script_btn.bind("<F2>", lambda e, n=name, c=container: self.start_rename(n, c))
            
            container.script_name = name
    
    def select_script(self, container, label, name):
        if self.renaming_label:
            return
        
        for widget in self.scripts_frame.winfo_children():
            if isinstance(widget, tk.Frame):
                widget.config(bg="#1e1e1e")
                for child in widget.winfo_children():
                    if isinstance(child, tk.Label):
                        child.config(bg="#1e1e1e")
        
        container.config(bg="#094771")
        label.config(bg="#094771")
        self.selected_script = name
        
        self.win.focus_set()
        self.win.bind("<Delete>", lambda e: self.delete_script(name))
        self.win.bind("<F2>", lambda e: self.start_rename(name, container))
    
    def delete_script(self, name):
        if name in self.scripts:
            del self.scripts[name]
            self.save_scripts()
            self.refresh_script_list()
            self.log(f"Deleted '{name}'", "normal")
            self.selected_script = None
            self.win.unbind("<Delete>")
            self.win.unbind("<F2>")
    
    def start_rename(self, old_name, container):
        if self.renaming_label:
            return
        
        self.renaming_label = True
        
        for widget in container.winfo_children():
            widget.destroy()
        
        entry = tk.Entry(
            container,
            bg="#094771",
            fg="#cccccc",
            font=self.script_font,
            relief="flat",
            bd=0,
            insertbackground="#ffffff"
        )
        entry.pack(fill="x", padx=4, pady=2)
        entry.insert(0, old_name)
        entry.focus()
        entry.select_range(0, tk.END)
        
        def finish_rename(event=None):
            new_name = entry.get().strip()
            if new_name and new_name != old_name:
                if new_name in self.scripts:
                    self.log(f"Script '{new_name}' already exists!", "error")
                    self.renaming_label = None
                    self.refresh_script_list()
                    return
                self.scripts[new_name] = self.scripts.pop(old_name)
                self.save_scripts()
                self.log(f"Renamed '{old_name}' to '{new_name}'", "normal")
            self.renaming_label = None
            self.refresh_script_list()
        
        def cancel_rename(event=None):
            self.renaming_label = None
            self.refresh_script_list()
        
        entry.bind("<Return>", finish_rename)
        entry.bind("<Escape>", cancel_rename)
        entry.bind("<FocusOut>", cancel_rename)
    
    def save_script(self):
        code = self.editor.text.get("1.0", tk.END).strip()
        if not code:
            self.log("Nothing to save!", "error")
            return
        
        name = f"Script {self.script_counter}"
        while name in self.scripts:
            self.script_counter += 1
            name = f"Script {self.script_counter}"
        
        self.scripts[name] = code
        self.save_scripts()
        self.refresh_script_list()
        self.log(f"Saved '{name}'", "success")
        self.script_counter += 1
    
    def load_script(self, name):
        if name in self.scripts:
            self.editor.text.delete("1.0", tk.END)
            self.editor.text.insert("1.0", self.scripts[name])
            self.editor.update_linenumbers()
            self.log(f"Loaded '{name}'", "normal")
    
    def kill_roblox(self):
        try:
            import subprocess
            subprocess.run(["taskkill", "/F", "/IM", "RobloxPlayerBeta.exe"], 
                          capture_output=True, timeout=5)
            self.log("Killed Roblox process", "normal")
            self.update_title("Not Attached")
            self.pm = None
            self.funcs = None
        except Exception as e:
            self.log(f"Kill error: {str(e)}", "error")
    
    def attach_to_roblox(self):
        try:
            self.pm = pymem.Pymem("RobloxPlayerBeta.exe")
            self.funcs = MemFunctions(self.pm, self.offsets.offsets, parent=self)
            self.log(f"Attached to Roblox (Base: 0x{self.pm.base_address:X})", "success")
            self.update_title(f"Attached - Base: 0x{self.pm.base_address:X}")
            
            self.log("Verifying offsets...", "normal")
            dm = self.funcs.get_datamodel()
            if dm:
                self.log(f"DataModel found at 0x{dm:X}", "success")
                
                # Check if character is loaded
                import time
                time.sleep(0.5)
                char = self.funcs.get_character()
                if char:
                    self.log(f"Character found at 0x{char:X}", "success")
                    hum = self.funcs.get_humanoid()
                    if hum:
                        self.log(f"Humanoid found at 0x{hum:X} - Ready!", "success")
                    else:
                        self.log("Humanoid not found yet - Try spawning in game first", "normal")
                else:
                    self.log("Character not loaded yet - Join a game first", "normal")
            else:
                self.log("Warning: DataModel not found - offsets may be outdated", "error")
            
            return True
        except Exception as e:
            self.log(f"Failed to attach: {str(e)}", "error")
            self.update_title("Not Attached")
            self.pm = None
            self.funcs = None
            return False
    
    def check_and_reattach(self):
        if self.pm:
            try:
                if not self.pm.process_handle or self.pm.process_handle == -1:
                    self.pm = None
                    self.funcs = None
                    self.update_title("Not Attached")
            except:
                self.pm = None
                self.funcs = None
                self.update_title("Not Attached")
        
        if not self.pm or not self.funcs:
            return self.attach_to_roblox()
        return True
    
    def log(self, msg, msg_type="normal"):
        self.console.config(state='normal')
        self.console.delete("1.0", tk.END)
        lines = []
        
        if hasattr(self, '_console_history'):
            lines = self._console_history
        else:
            self._console_history = []
            lines = self._console_history
        
        lines.append((msg, msg_type))
        if len(lines) > 100:
            lines = lines[-100:]
        self._console_history = lines
        
        for line_msg, line_type in lines:
            self.console.insert(tk.END, line_msg + "\n", line_type)
        
        self.console.see(tk.END)
        self.console.config(state='disabled')
    
    def update_title(self, status="Not Attached"):
        self.win.title(f"dotdev | {status}")
    
    def stop_script(self):
        self.stop_execution = True
        self.log("Stopping script execution...", "normal")
        if self.execution_thread and self.execution_thread.is_alive():
            self.execution_thread.join(timeout=1.0)
        self.log("Script stopped", "success")
    
    def execute(self):
        if not self.check_and_reattach():
            self.log("Not attached to Roblox!", "error")
            return
        
        if self.execution_thread and self.execution_thread.is_alive():
            self.log("Script already running! Click Stop first.", "error")
            return
        
        self.stop_execution = False
        self.execution_thread = threading.Thread(target=self._execute_thread, daemon=True)
        self.execution_thread.start()
    
    def _execute_thread(self):
        try:
            code = self.editor.text.get("1.0", tk.END).strip()
            
            # Convert Luau syntax to Python
            code = self.convert_luau_to_python(code)
            
            import sys
            from io import StringIO
            
            old_stdout = sys.stdout
            sys.stdout = StringIO()
            
            namespace = {
                "speed": self.funcs.speed,
                "fov": self.funcs.fov,
                "noclip": self.funcs.noclip,
                "jump": self.funcs.jump,
                "hipheight": self.funcs.hipheight,
                "gravity": self.funcs.gravity,
                "fullbright": self.funcs.fullbright,
                "removefog": self.funcs.removefog,
                "gethealth": self.funcs.gethealth,
                "getpos": self.funcs.getpos,
                "keyboard_press": self.funcs.keyboard_press,
                "keybind": self.funcs.keybind,
                "debug": self.funcs.debug,
                "maxzoom": self.funcs.maxzoom,
                "fling": self.funcs.fling,
                "userid": self.funcs.userid,
                "accountage": self.funcs.accountage,
                "overlay": self.overlay_ui.toggle_visibility,
                "wait_for_character": self.wait_for_character,
                "check_character": self.check_character,
                "print": lambda *args, **kwargs: self.log(" ".join(map(str, args)), "print"),
                "True": True,
                "False": False,
                "true": True,
                "false": False,
                "time": __import__("time"),
                "stop_execution": lambda: self.stop_execution
            }
            
            exec(code, namespace)
            
            output = sys.stdout.getvalue()
            sys.stdout = old_stdout
            
            if output.strip():
                for line in output.strip().split('\n'):
                    self.log(line, "print")
                
        except Exception as e:
            import sys
            sys.stdout = old_stdout
            self.log(f"Error: {str(e)}", "error")
    
    def convert_luau_to_python(self, code):
        """Convert Luau syntax to Python"""
        lines = code.split('\n')
        converted = []
        indent_level = 0
        
        for line in lines:
            stripped = line.strip()
            
            # Skip empty lines
            if not stripped:
                converted.append('')
                continue
            
            # Convert comments
            if stripped.startswith('--'):
                converted.append('#' + stripped[2:])
                continue
            
            # Handle inline comments
            if '--' in line:
                code_part, comment_part = line.split('--', 1)
                line = code_part + ' #' + comment_part
                stripped = line.strip()
            
            # Track indentation for 'end' keywords
            if stripped == 'end':
                indent_level = max(0, indent_level - 1)
                continue
            
            # Remove 'local' keyword
            stripped = stripped.replace('local ', '')
            
            # Convert function declarations
            if stripped.startswith('function'):
                stripped = stripped.replace('function ', 'def ', 1)
                if not stripped.endswith(':'):
                    if ')' in stripped:
                        stripped = stripped.rstrip() + ':'
                    else:
                        stripped = stripped + '():'
                converted.append('    ' * indent_level + stripped)
                indent_level += 1
                continue
            
            # Convert for loops
            if stripped.startswith('for '):
                # for i = 1, 10 do -> for i in range(1, 11):
                if '=' in stripped and ' do' in stripped:
                    parts = stripped.replace('for ', '').replace(' do', '').split('=')
                    var = parts[0].strip()
                    range_parts = parts[1].strip().split(',')
                    start = range_parts[0].strip()
                    end = range_parts[1].strip()
                    # Lua ranges are inclusive, Python range is exclusive
                    stripped = f'for {var} in range({start}, {int(end)+1}):'
                converted.append('    ' * indent_level + stripped)
                indent_level += 1
                continue
            
            # Convert while loops
            if stripped.startswith('while '):
                stripped = stripped.replace(' do', ':')
                if not stripped.endswith(':'):
                    stripped = stripped + ':'
                converted.append('    ' * indent_level + stripped)
                indent_level += 1
                continue
            
            # Convert if/elseif/else
            if stripped.startswith('if '):
                stripped = stripped.replace(' then', ':')
                if not stripped.endswith(':'):
                    stripped = stripped + ':'
                converted.append('    ' * indent_level + stripped)
                indent_level += 1
                continue
            
            if stripped.startswith('elseif '):
                indent_level = max(0, indent_level - 1)
                stripped = stripped.replace('elseif ', 'elif ')
                stripped = stripped.replace(' then', ':')
                if not stripped.endswith(':'):
                    stripped = stripped + ':'
                converted.append('    ' * indent_level + stripped)
                indent_level += 1
                continue
            
            if stripped == 'else':
                indent_level = max(0, indent_level - 1)
                converted.append('    ' * indent_level + 'else:')
                indent_level += 1
                continue
            
            # Convert boolean values
            stripped = stripped.replace(' true', ' True')
            stripped = stripped.replace(' false', ' False')
            stripped = stripped.replace('(true)', '(True)')
            stripped = stripped.replace('(false)', '(False)')
            if stripped.startswith('true'):
                stripped = 'True' + stripped[4:]
            if stripped.startswith('false'):
                stripped = 'False' + stripped[5:]
            
            # Convert operators
            stripped = stripped.replace('~=', '!=')
            stripped = stripped.replace('..', '+')  # String concatenation
            
            # Convert wait() to time.sleep()
            stripped = stripped.replace('wait(', 'time.sleep(')
            
            # Convert tostring()
            stripped = stripped.replace('tostring(', 'str(')
            
            # Add proper indentation
            converted.append('    ' * indent_level + stripped)
        
        return '\n'.join(converted)
    
    def clear(self):
        self.editor.text.delete("1.0", tk.END)
    
    def wait_for_character(self, timeout=10):
        """Wait for character to load in game"""
        if not self.funcs:
            self.log("Not attached to Roblox!", "error")
            return False
        
        import time
        start_time = time.time()
        self.log("Waiting for character to load...", "normal")
        
        while time.time() - start_time < timeout:
            char = self.funcs.get_character()
            if char:
                hum = self.funcs.get_humanoid()
                if hum:
                    self.log("Character loaded successfully!", "success")
                    return True
            time.sleep(0.5)
        
        self.log("Character not found - Make sure you're spawned in game!", "error")
        return False
    
    def check_character(self):
        """Check if character is currently loaded"""
        if not self.funcs:
            self.log("Not attached to Roblox!", "error")
            return False
        
        char = self.funcs.get_character()
        if char:
            hum = self.funcs.get_humanoid()
            if hum:
                self.log(f"Character: 0x{char:X} | Humanoid: 0x{hum:X}", "success")
                return True
            else:
                self.log("Character found but Humanoid missing!", "error")
                return False
        else:
            self.log("Character not found - Join a game and spawn!", "error")
            return False
    
    def start(self):
        self.win.mainloop()

if __name__ == "__main__":
    app = RobloxMemEditor()
    app.start()
