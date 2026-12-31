const users = new Map();

function addUser(name) {
  const id = users.size + 1;
  users.set(id, name);
  return id;
}

function findUser(id) {
  return users.get(id);
}

module.exports = { addUser, findUser };
