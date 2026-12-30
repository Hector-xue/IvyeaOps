package com.ivyea.ops.mobile;

import android.content.SharedPreferences;
import java.util.ArrayList;
import java.util.UUID;
import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Only display metadata. Browser accounts, sessions, and tasks stay in their own origins. */
final class Computers {
    static final class Device {
        final String id;
        final Endpoint endpoint;
        String name;
        long lastOpened;
        boolean shortcut;

        Device(String id, Endpoint endpoint, String name) {
            this.id = id;
            this.endpoint = endpoint;
            this.name = name;
        }

        String address() {
            return endpoint.origin.substring("https://".length());
        }
    }

    private final SharedPreferences prefs;
    final ArrayList<Device> items = new ArrayList<>();

    Computers(SharedPreferences prefs) {
        this.prefs = prefs;
        try {
            JSONArray list = new JSONArray(prefs.getString("hosts", "[]"));
            for (int i = 0; i < list.length(); i++) {
                JSONObject row = list.getJSONObject(i);
                Device device = new Device(UUID.fromString(row.getString("id")).toString(),
                        Endpoint.parse(row.getString("origin")), Endpoint.nickname(row.getString("name")));
                device.lastOpened = row.optLong("lastOpened");
                device.shortcut = row.optBoolean("shortcut");
                items.add(device);
            }
        } catch (JSONException | IllegalArgumentException e) {
            throw new IllegalStateException("本机的电脑清单无法读取。请先检查应用存储。", e);
        }
    }

    Device lookup(String id) {
        for (Device d : items) if (d.id.equals(id)) return d;
        return null;
    }

    void checkName(String name, Device except) {
        for (Device d : items) {
            if (d != except && d.name.equalsIgnoreCase(name))
                throw new IllegalArgumentException("这个名称已经在用，请换一个容易区分的名字。");
        }
    }

    void add(Endpoint endpoint, String name) {
        for (Device d : items) {
            if (d.endpoint.host.equals(endpoint.host))
                throw new IllegalArgumentException("已有同名主机「" + d.name + "」。多台电脑请使用不同域名。");
        }
        checkName(name, null);
        items.add(0, new Device(UUID.randomUUID().toString(), endpoint, name));
        save();
    }

    void save() {
        JSONArray list = new JSONArray();
        try {
            for (Device d : items) {
                list.put(new JSONObject().put("id", d.id).put("name", d.name)
                        .put("origin", d.endpoint.origin).put("lastOpened", d.lastOpened)
                        .put("shortcut", d.shortcut));
            }
        } catch (JSONException error) {
            throw new IllegalStateException(error);
        }
        prefs.edit().putString("hosts", list.toString()).apply();
    }
}
