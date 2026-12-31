const express = require("express");
const { addUser, findUser } = require("./users");

const app = express();
const router = express.Router();

router.post("/users", (req, res) => res.json({ id: addUser(req.query.name) }));
router.get("/users/:id", (req, res) => res.json({ name: findUser(Number(req.params.id)) }));

app.use("/api", router);
app.get("/health", (req, res) => res.json({ ok: true }));

module.exports = app;
