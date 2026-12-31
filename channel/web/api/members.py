"""The people who share this instance (/api/members) and the folders the team
page sorts them and the Agents into (/api/team).

Admins add, edit and remove members. Everyone may see who is on the team,
and change their own name, password and linked IM accounts.
"""

import json

import web

from agent import members, org
from agent.members import Member, MemberError
from channel.web.api.devices import current_device_id
from channel.web.core import access, devices
from channel.web.core._common import _is_password_enabled, _require_auth
from common import i18n
from common.log import logger
from config import _mask_value


def _json(payload: dict) -> str:
    web.header("Content-Type", "application/json; charset=utf-8")
    return json.dumps(payload, ensure_ascii=False)


def _error(e: MemberError) -> str:
    return _json({"status": "error", "reason": e.reason, "message": str(e)})


def _body() -> dict:
    try:
        data = json.loads(web.data() or b"{}")
    except (TypeError, ValueError):
        data = {}
    return data if isinstance(data, dict) else {}


def _identity_view(item: dict) -> dict:
    from agent.guest import contacts, store
    from agent.task.targets import channel_label, has_real_name

    contact = {}
    try:
        row = store.get_contact(item["instance_id"], item["external_id"])
        contact = contacts.across_bots(row) if row else {}
    except Exception as e:
        logger.debug(f"[Members] Contact lookup failed: {e}")
    linked_as = item["name"] if has_real_name(item["name"]) else ""
    return {
        "id": item["id"],
        "channel_type": item["source"],
        "channel_label": channel_label(item["source"]),
        "instance_id": item["instance_id"],
        "name": contact.get("name") or linked_as or members.name_of(item["member_id"]),
        "avatar": contact.get("avatar") or "",
    }


def _contact(raw) -> dict:
    """The person on a channel an admin picked, as recorded when they wrote."""
    from agent.guest import store

    raw = raw if isinstance(raw, dict) else {}
    row = store.get_contact(str(raw.get("instance_id") or ""), str(raw.get("id") or ""))
    if row is None or row["kind"] != "user" or row["source"] == "web":
        raise MemberError("not_found", i18n.t("用户不存在", "User not found"))
    return row


def _link_contact(member_id: str, row: dict) -> None:
    from agent.task.targets import has_real_name

    members.link(member_id, row["source"], row["instance_id"], row["external_id"],
                 row.get("person_id") or "",
                 row.get("alias") or (row["name"] if has_real_name(row["name"]) else ""))


def avatar_of(member_id: str) -> str:
    """The picture they uploaded, else one of an IM account they linked."""
    return members.avatar_of(member_id) or next(
        (i["avatar"] for i in map(_identity_view, members.identities(member_id)) if i["avatar"]), "")


def _view(member: Member, viewer: Member) -> dict:
    linked = [_identity_view(i) for i in members.identities(member.id)]
    view = {
        "id": member.id,
        "name": member.name,
        "avatar": members.avatar_of(member.id) or next((i["avatar"] for i in linked if i["avatar"]), ""),
        "own_avatar": bool(members.avatar_of(member.id)),
        "role": "owner" if member.is_owner else member.role,
        "disabled": member.disabled,
        "is_self": member.id == viewer.id,
    }
    if viewer.is_admin or member.id == viewer.id:
        view["username"] = member.username
        view["identities"] = linked
    if _may_set_env(member, viewer):
        view["env"] = [{"name": k, "value": _mask_value(v)} for k, v in members.env_of(member.id).items()]
    return view


def _may_set_env(member: Member, viewer: Member) -> bool:
    return member.id == viewer.id or (viewer.is_admin and not member.is_owner)


def _editable(member_id: str) -> tuple:
    """The caller and the member named in the path, whom they may edit."""
    person = access.current()
    if member_id == "me":
        member_id = person.id
    if not person.is_admin and member_id != person.id:
        raise access.forbidden()
    member = members.get(member_id)
    if member is None:
        raise MemberError("not_found", i18n.t("成员不存在", "Member not found"))
    return person, member


def _sign_out(member_id: str, keep: str = "") -> None:
    devices.remove_where(lambda d: d.get("member_id") == member_id and d.get("id") != keep)


class MembersHandler:
    def GET(self):
        _require_auth()
        person = access.current()
        return _json({
            "status": "success",
            "members": [_view(m, person) for m in members.list_members() if person.is_admin or not m.disabled],
            "me": person.id,
            "org": org.layout(),
            "password_set": _is_password_enabled(),
        })

    def POST(self):
        _require_auth()
        person = access.require_admin()
        if not _is_password_enabled():
            # Without it everyone who reaches the console is the owner.
            return _error(MemberError("password_required", i18n.t(
                "请先设置访问密码", "Set an access password first")))
        data = _body()
        try:
            if data.get("contact"):
                access.require_owner()
            contact = _contact(data["contact"]) if data.get("contact") else None
            member = members.create(data.get("name"), data.get("username"), data.get("password"),
                                    data.get("role") or members.MEMBER)
            if contact is not None:
                _link_contact(member.id, contact)
        except MemberError as e:
            return _error(e)
        return _json({"status": "success", "member": _view(member, person)})


class MemberHandler:
    def PATCH(self, member_id):
        _require_auth()
        data = _body()
        try:
            person, member = _editable(member_id)
            own = member.id == person.id
            # Like a password, how someone looks is theirs (or the owner's) to set.
            if {"password", "avatar"} & set(data):
                access.require_self_or_owner(member.id)
            allowed = ("name", "username", "password", "avatar", "role", "disabled") if person.is_admin \
                else ("name", "password", "avatar")
            changes = {k: data[k] for k in allowed if k in data}
            if own and {"role", "disabled"} & set(changes):
                raise MemberError("self_locked", i18n.t("不能修改自己的角色和状态",
                                                        "You cannot change your own role or status"))
            if member.is_owner and not person.is_owner:
                raise access.forbidden()
            if own and "password" in changes and not member.is_owner \
                    and not members.check_password(member.id, data.get("current_password")):
                raise MemberError("wrong_password", i18n.t("当前密码不正确", "The current password is wrong"))
            member = members.update(member.id, **changes)
        except MemberError as e:
            return _error(e)
        if "password" in changes or member.disabled:
            _sign_out(member.id, keep=current_device_id() if own else "")
        return _json({"status": "success", "member": _view(member, person)})

    def DELETE(self, member_id):
        _require_auth()
        person = access.require_admin()
        try:
            if member_id == person.id:
                raise MemberError("self_locked", i18n.t("不能删除自己", "You cannot remove yourself"))
            members.delete(member_id)
        except MemberError as e:
            return _error(e)
        _sign_out(member_id)
        return _json({"status": "success"})


class MemberContactsHandler:
    """People who have talked to a bot here, to pick a member's account from."""

    _LIMIT = 100

    def GET(self):
        _require_auth()
        access.require_owner()
        from agent.guest import store
        from agent.guest.contacts import merge_contacts
        from agent.task.targets import channel_label

        rows = [r for r in store.list_contacts() if r["kind"] == "user" and r["source"] != "web"]
        found = merge_contacts(rows, web.input(query="").query)[:self._LIMIT]
        return _json({"status": "success", "contacts": [
            {**c, "channel_label": channel_label(c["channel_type"])} for c in found]})


class MemberIdentitiesHandler:
    def POST(self, member_id):
        """Link someone who has talked to a bot, without a code. The owner's
        alone: everyone else proves an account is theirs with a code."""
        _require_auth()
        person = access.require_owner()
        try:
            _, member = _editable(member_id)
            _link_contact(member.id, _contact(_body()))
        except MemberError as e:
            return _error(e)
        return _json({"status": "success", "member": _view(member, person)})


class MemberLinkHandler:
    """Linking an IM account: a code the member sends to any bot here."""

    def GET(self, member_id):
        _require_auth()
        try:
            person, member = _editable(member_id)
        except MemberError as e:
            return _error(e)
        return _json({"status": "success", "member": _view(member, person)})

    def POST(self, member_id):
        _require_auth()
        try:
            _, member = _editable(member_id)
        except MemberError as e:
            return _error(e)
        access.require_self_or_owner(member.id)
        return _json({"status": "success", **members.new_link_code(member.id)})


class MemberIdentityHandler:
    def DELETE(self, member_id, identity_id):
        _require_auth()
        try:
            person, member = _editable(member_id)
        except MemberError as e:
            return _error(e)
        access.require_self_or_owner(member.id)
        members.unlink(member.id, int(identity_id))
        return _json({"status": "success", "member": _view(member, person)})


def _change_env(member_id: str, change) -> str:
    _require_auth()
    try:
        person, member = _editable(member_id)
        if not _may_set_env(member, person):
            raise access.forbidden()
        change(member.id)
    except MemberError as e:
        return _error(e)
    # A skill that needs the variable may have become usable, or stopped being.
    try:
        from bridge.bridge import Bridge

        Bridge().get_agent_bridge().refresh_all_skills()
    except Exception as e:
        logger.warning(f"[Members] Failed to refresh skills: {e}")
    return _json({"status": "success", "member": _view(member, person)})


class MemberEnvHandler:
    """A member's own variables. Values go in and never come back out."""

    def POST(self, member_id):
        data = _body()
        return _change_env(member_id, lambda mid: members.set_env(mid, data.get("name"), data.get("value")))


class MemberEnvItemHandler:
    def DELETE(self, member_id, name):
        return _change_env(member_id, lambda mid: members.delete_env(mid, name))


def _arrange(change) -> str:
    _require_auth()
    access.require_admin()
    try:
        made = change(_body())
    except MemberError as e:
        return _error(e)
    return _json({"status": "success", "org": org.layout(), **({"id": made} if made else {})})


class TeamFoldersHandler:
    def POST(self):
        return _arrange(lambda data: org.create_folder(data.get("name"), str(data.get("parent_id") or "")))


class TeamFolderHandler:
    def PATCH(self, folder_id):
        def change(data):
            parent = data.get("parent_id")
            org.update_folder(folder_id, name=data.get("name"), parent_id=None if parent is None else str(parent))
        return _arrange(change)

    def DELETE(self, folder_id):
        return _arrange(lambda data: org.delete_folder(folder_id))


class TeamPlaceHandler:
    def POST(self):
        return _arrange(lambda data: org.place(str(data.get("kind") or ""), str(data.get("id") or ""),
                                               str(data.get("folder_id") or "")))
